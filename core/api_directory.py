"""Searchable on-demand catalog of curated zero-key public APIs (installable per account)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from core.config import BASE_DIR
from core.integration.security import validate_public_url

DEFAULT_PUBLIC_APIS_CACHE = BASE_DIR / "data" / "public_apis_cache.json"
PUBLIC_APIS_README_URL = "https://raw.githubusercontent.com/public-apis/public-apis/master/README.md"

# Curated, verified zero-key HTTPS public APIs kept out of default active routing
# until the user installs/enables specific entries in 1 click.
FREE_API_DIRECTORY: tuple[dict[str, Any], ...] = (
    # --- Dev & Packages ---
    {"name": "go_proxy", "display_name": "Go Module Proxy API", "category": "dev", "kind": "dev",
     "base_url": "https://proxy.golang.org", "allowed_hosts": ["proxy.golang.org"],
     "sample_endpoint": "/golang.org/x/text/@latest", "description": "Go module latest versions and release timestamps."},
    {"name": "rubygems", "display_name": "RubyGems Registry API", "category": "dev", "kind": "dev",
     "base_url": "https://rubygems.org/api/v1", "allowed_hosts": ["rubygems.org"],
     "sample_endpoint": "/gems/rails.json", "description": "Ruby gem versions, downloads, authors, and dependencies."},
    {"name": "maven_central", "display_name": "Maven Central Search API", "category": "dev", "kind": "dev",
     "base_url": "https://search.maven.org/solrsearch", "allowed_hosts": ["search.maven.org"],
     "sample_endpoint": "/select?q=junit&rows=3&wt=json", "description": "Java/Kotlin/JVM artifact versions and Maven coordinates."},
    {"name": "packagist", "display_name": "Packagist PHP Composer API", "category": "dev", "kind": "dev",
     "base_url": "https://repo.packagist.org", "allowed_hosts": ["repo.packagist.org"],
     "sample_endpoint": "/p2/laravel/framework.json", "description": "PHP Composer package releases and metadata."},
    {"name": "nuget", "display_name": "NuGet .NET Registry API", "category": "dev", "kind": "dev",
     "base_url": "https://azuresearch-usnc.nuget.org", "allowed_hosts": ["azuresearch-usnc.nuget.org"],
     "sample_endpoint": "/query?q=Newtonsoft.Json&take=3", "description": ".NET / C# NuGet package search and versions."},
    {"name": "hex_pm", "display_name": "Hex.pm Elixir/Erlang API", "category": "dev", "kind": "dev",
     "base_url": "https://hex.pm/api", "allowed_hosts": ["hex.pm"],
     "sample_endpoint": "/packages/phoenix", "description": "Elixir and Erlang package registry metadata."},
    {"name": "pub_dev", "display_name": "pub.dev Dart/Flutter API", "category": "dev", "kind": "dev",
     "base_url": "https://pub.dev/api", "allowed_hosts": ["pub.dev"],
     "sample_endpoint": "/packages/dio", "description": "Dart and Flutter package versions and scores."},
    {"name": "gitlab_public", "display_name": "GitLab Public REST API", "category": "dev", "kind": "research",
     "base_url": "https://gitlab.com/api/v4", "allowed_hosts": ["gitlab.com"],
     "sample_endpoint": "/projects?search=gnome&per_page=3", "description": "Search public GitLab repositories and releases."},
    {"name": "codeberg", "display_name": "Codeberg Forgejo API", "category": "dev", "kind": "research",
     "base_url": "https://codeberg.org/api/v1", "allowed_hosts": ["codeberg.org"],
     "sample_endpoint": "/repos/search?q=forgejo&limit=3", "description": "Search open-source repos hosted on Codeberg."},
    {"name": "jsdelivr_stats", "display_name": "jsDelivr CDN Package Stats", "category": "dev", "kind": "dev",
     "base_url": "https://data.jsdelivr.com/v1", "allowed_hosts": ["data.jsdelivr.com"],
     "sample_endpoint": "/packages/npm/react", "description": "Open-source npm/GitHub CDN file listings and versions."},
    {"name": "endoflife_date", "display_name": "endoflife.date Release Tracker", "category": "dev", "kind": "dev",
     "base_url": "https://endoflife.date/api", "allowed_hosts": ["endoflife.date"],
     "sample_endpoint": "/python.json", "description": "LTS, release dates, and EOL dates for Python, Node, Ubuntu, etc."},
    {"name": "pypi_stats", "display_name": "PyPIStats Download Counts", "category": "dev", "kind": "dev",
     "base_url": "https://pypistats.org/api", "allowed_hosts": ["pypistats.org"],
     "sample_endpoint": "/packages/requests/recent", "description": "Recent daily/weekly/monthly Python package download stats."},
    {"name": "npm_downloads", "display_name": "npm Downloads Count API", "category": "dev", "kind": "dev",
     "base_url": "https://api.npmjs.org", "allowed_hosts": ["api.npmjs.org"],
     "sample_endpoint": "/downloads/point/last-week/vite", "description": "Weekly and monthly npm download statistics."},
    # --- Security & Network ---
    {"name": "nvd_cve", "display_name": "NIST NVD CVE 2.0 API", "category": "security", "kind": "security",
     "base_url": "https://services.nvd.nist.gov/rest/json", "allowed_hosts": ["services.nvd.nist.gov"],
     "sample_endpoint": "/cves/2.0?resultsPerPage=3", "description": "Official US National Vulnerability Database CVE records."},
    {"name": "circl_cve", "display_name": "CIRCL Vulnerability Search API", "category": "security", "kind": "security",
     "base_url": "https://cve.circl.lu/api", "allowed_hosts": ["cve.circl.lu"],
     "sample_endpoint": "/last/5", "description": "Recent CVEs and vendor/product advisory search."},
    {"name": "crt_sh", "display_name": "crt.sh Certificate Transparency", "category": "security", "kind": "security",
     "base_url": "https://crt.sh", "allowed_hosts": ["crt.sh"],
     "sample_endpoint": "/?q=github.com&output=json", "description": "SSL/TLS certificate transparency log lookup by domain."},
    {"name": "cloudflare_doh", "display_name": "Cloudflare DNS-over-HTTPS", "category": "security", "kind": "network",
     "base_url": "https://cloudflare-dns.com", "allowed_hosts": ["cloudflare-dns.com"],
     "sample_endpoint": "/dns-query?name=example.com&type=A", "description": "Resolve A/AAAA/MX/TXT DNS records via HTTPS JSON."},
    {"name": "google_doh", "display_name": "Google Public DNS JSON API", "category": "security", "kind": "network",
     "base_url": "https://dns.google", "allowed_hosts": ["dns.google"],
     "sample_endpoint": "/resolve?name=example.com&type=A", "description": "Google Public DNS JSON resolver."},
    {"name": "ripestat", "display_name": "RIPEstat IP & ASN API", "category": "security", "kind": "network",
     "base_url": "https://stat.ripe.net/data", "allowed_hosts": ["stat.ripe.net"],
     "sample_endpoint": "/network-info/data.json?resource=1.1.1.1", "description": "BGP routing, ASN ownership, and IP prefix lookup."},
    {"name": "rdap_org", "display_name": "RDAP.org Domain Registration", "category": "security", "kind": "network",
     "base_url": "https://rdap.org",
     "allowed_hosts": ["rdap.org", "rdap.verisign.com", "rdap.arin.net", "rdap.ripe.net", "rdap.apnic.net", "rdap.lacnic.net", "rdap.afrinic.net", "rdap.publicinterestregistry.org"],
     "sample_endpoint": "/domain/example.com", "description": "Structured modern WHOIS/RDAP domain registration data."},
    # --- Science, Research & Space ---
    {"name": "europe_pmc", "display_name": "Europe PMC Life Sciences API", "category": "science", "kind": "research",
     "base_url": "https://www.ebi.ac.uk/europepmc/webservices/rest", "allowed_hosts": ["www.ebi.ac.uk"],
     "sample_endpoint": "/search?query=crispr&format=json&pageSize=3", "description": "Open access biomedical abstracts, preprints, and citations."},
    {"name": "inspire_hep", "display_name": "INSPIRE-HEP Physics Literature", "category": "science", "kind": "research",
     "base_url": "https://inspirehep.net/api", "allowed_hosts": ["inspirehep.net"],
     "sample_endpoint": "/literature?q=higgs&size=3", "description": "High-energy physics papers, citations, and CERN records."},
    {"name": "spacedevs_ll2", "display_name": "Launch Library 2 (SpaceDevs)", "category": "science", "kind": "science",
     "base_url": "https://ll.thespacedevs.com/2.2.0", "allowed_hosts": ["ll.thespacedevs.com"],
     "sample_endpoint": "/launch/upcoming/?limit=3", "description": "Upcoming rocket launches, agencies, and spacecraft events."},
    {"name": "nasa_demo", "display_name": "NASA Open API (DEMO_KEY)", "category": "science", "kind": "science",
     "base_url": "https://api.nasa.gov", "allowed_hosts": ["api.nasa.gov"],
     "sample_endpoint": "/planetary/apod?api_key=DEMO_KEY", "description": "NASA Astronomy Picture of the Day & Mars/NEO data."},
    {"name": "open_notify_iss", "display_name": "ISS Live Position (Open Notify)", "category": "science", "kind": "science",
     "base_url": "http://api.open-notify.org", "allowed_hosts": ["api.open-notify.org"],
     "sample_endpoint": "/iss-now.json", "description": "Live International Space Station coordinates & crew."},
    {"name": "noaa_nws", "display_name": "US National Weather Service API", "category": "science", "kind": "weather",
     "base_url": "https://api.weather.gov", "allowed_hosts": ["api.weather.gov"],
     "sample_endpoint": "/alerts/active?status=actual", "description": "Official US forecasts and severe weather alerts."},
    {"name": "open_elevation", "display_name": "Open-Elevation API", "category": "science", "kind": "geo",
     "base_url": "https://api.open-elevation.com/api/v1", "allowed_hosts": ["api.open-elevation.com"],
     "sample_endpoint": "/lookup?locations=27.9881,86.9250", "description": "Terrain elevation lookup from latitude/longitude."},
    {"name": "sunrise_sunset", "display_name": "Sunrise-Sunset Solar Times", "category": "science", "kind": "geo",
     "base_url": "https://api.sunrise-sunset.org", "allowed_hosts": ["api.sunrise-sunset.org"],
     "sample_endpoint": "/json?lat=13.0827&lng=80.2707&formatted=0", "description": "Sunrise, sunset, solar noon, and twilight times."},
    {"name": "gbif_species", "display_name": "GBIF Biodiversity Database", "category": "science", "kind": "science",
     "base_url": "https://api.gbif.org/v1", "allowed_hosts": ["api.gbif.org"],
     "sample_endpoint": "/species/search?q=Panthera&limit=3", "description": "Global species taxonomy and occurrence records."},
    {"name": "world_bank", "display_name": "World Bank Indicators API", "category": "science", "kind": "research",
     "base_url": "https://api.worldbank.org/v2", "allowed_hosts": ["api.worldbank.org"],
     "sample_endpoint": "/country/IND/indicator/SP.POP.TOTL?format=json&per_page=3", "description": "Global economic, demographic, and development indicators."},
    # --- Reference, Knowledge & Art ---
    {"name": "wikidata", "display_name": "Wikidata Entity Search API", "category": "reference", "kind": "research",
     "base_url": "https://www.wikidata.org/w/api.php", "allowed_hosts": ["www.wikidata.org"],
     "sample_endpoint": "?action=wbsearchentities&search=Ada+Lovelace&language=en&format=json", "description": "Structured knowledge-graph entities and Q-IDs."},
    {"name": "wikimedia_rest", "display_name": "Wikimedia REST Page Summaries", "category": "reference", "kind": "research",
     "base_url": "https://en.wikipedia.org/api/rest_v1", "allowed_hosts": ["en.wikipedia.org"],
     "sample_endpoint": "/page/summary/Python_(programming_language)", "description": "Clean Wikipedia lead summaries and On-This-Day events."},
    {"name": "datamuse", "display_name": "Datamuse Word & Synonym API", "category": "reference", "kind": "reference",
     "base_url": "https://api.datamuse.com", "allowed_hosts": ["api.datamuse.com"],
     "sample_endpoint": "/words?rel_syn=fast&max=5", "description": "Synonyms, rhymes, related terms, and lexical queries."},
    {"name": "internet_archive", "display_name": "Internet Archive Search API", "category": "reference", "kind": "research",
     "base_url": "https://archive.org", "allowed_hosts": ["archive.org"],
     "sample_endpoint": "/advancedsearch.php?q=unix&rows=3&output=json", "description": "Search Internet Archive books, audio, video, and software."},
    {"name": "met_museum", "display_name": "Metropolitan Museum of Art API", "category": "reference", "kind": "reference",
     "base_url": "https://collectionapi.metmuseum.org/public/collection/v1", "allowed_hosts": ["collectionapi.metmuseum.org"],
     "sample_endpoint": "/objects/436535", "description": "Public-domain artworks and museum object metadata."},
    {"name": "artic_museum", "display_name": "Art Institute of Chicago API", "category": "reference", "kind": "reference",
     "base_url": "https://api.artic.edu/api/v1", "allowed_hosts": ["api.artic.edu"],
     "sample_endpoint": "/artworks/search?q=monet&limit=3", "description": "Search artworks, artists, and exhibition history."},
    {"name": "universities_hipolabs", "display_name": "World Universities Directory", "category": "reference", "kind": "reference",
     "base_url": "http://universities.hipolabs.com", "allowed_hosts": ["universities.hipolabs.com"],
     "sample_endpoint": "/search?country=India", "description": "Global directory of university names and official domains."},
    {"name": "zippopotam", "display_name": "Zippopotam Postal Code API", "category": "reference", "kind": "geo",
     "base_url": "https://api.zippopotam.us", "allowed_hosts": ["api.zippopotam.us"],
     "sample_endpoint": "/us/90210", "description": "Postal/ZIP code to city, state, and coordinates."},
    # --- Finance & Economics ---
    {"name": "sec_edgar", "display_name": "SEC EDGAR Submissions API", "category": "finance", "kind": "finance",
     "base_url": "https://data.sec.gov/api/xbrl", "allowed_hosts": ["data.sec.gov"],
     "sample_endpoint": "/companyfacts/CIK0000320193.json", "description": "Official US SEC public company XBRL financial facts."},
    {"name": "us_treasury", "display_name": "US Treasury Fiscal Data API", "category": "finance", "kind": "finance",
     "base_url": "https://api.fiscaldata.treasury.gov/services/api/fiscal_service", "allowed_hosts": ["api.fiscaldata.treasury.gov"],
     "sample_endpoint": "/v2/accounting/od/debt_to_penny?page[size]=3", "description": "US Treasury debt, exchange rates, and interest rates."},
    {"name": "coinpaprika", "display_name": "CoinPaprika Crypto Market API", "category": "finance", "kind": "finance",
     "base_url": "https://api.coinpaprika.com/v1", "allowed_hosts": ["api.coinpaprika.com"],
     "sample_endpoint": "/tickers/btc-bitcoin", "description": "Cryptocurrency market caps, volumes, and prices."},
    {"name": "coinbase_rates", "display_name": "Coinbase Spot Exchange Rates", "category": "finance", "kind": "finance",
     "base_url": "https://api.coinbase.com/v2", "allowed_hosts": ["api.coinbase.com"],
     "sample_endpoint": "/exchange-rates?currency=USD", "description": "Fiat and crypto spot exchange rates without API keys."},
    {"name": "fear_greed_index", "display_name": "Crypto Fear & Greed Index", "category": "finance", "kind": "finance",
     "base_url": "https://api.alternative.me", "allowed_hosts": ["api.alternative.me"],
     "sample_endpoint": "/fng/?limit=3", "description": "Daily crypto market sentiment index."},
    # --- Food, Health & Everyday ---
    {"name": "open_food_facts", "display_name": "Open Food Facts API", "category": "everyday", "kind": "reference",
     "base_url": "https://world.openfoodfacts.org/api/v2", "allowed_hosts": ["world.openfoodfacts.org"],
     "sample_endpoint": "/product/737628064502.json", "description": "Barcode nutrition facts, ingredients, and Nutri-Score."},
    {"name": "openfda", "display_name": "OpenFDA Drugs & Recalls API", "category": "everyday", "kind": "research",
     "base_url": "https://api.fda.gov", "allowed_hosts": ["api.fda.gov"],
     "sample_endpoint": "/drug/label.json?limit=1", "description": "FDA drug labels, adverse events, and recall notices."},
    {"name": "themealdb", "display_name": "TheMealDB Recipes API", "category": "everyday", "kind": "reference",
     "base_url": "https://www.themealdb.com/api/json/v1/1", "allowed_hosts": ["www.themealdb.com"],
     "sample_endpoint": "/search.php?s=Arrabiata", "description": "Recipes, ingredients, categories, and cooking instructions."},
    {"name": "thecocktaildb", "display_name": "TheCocktailDB Drinks API", "category": "everyday", "kind": "reference",
     "base_url": "https://www.thecocktaildb.com/api/json/v1/1", "allowed_hosts": ["www.thecocktaildb.com"],
     "sample_endpoint": "/search.php?s=mojito", "description": "Drink recipes and ingredient breakdowns."},
    {"name": "open_brewery", "display_name": "Open Brewery DB", "category": "everyday", "kind": "reference",
     "base_url": "https://api.openbrewerydb.org/v1", "allowed_hosts": ["api.openbrewerydb.org"],
     "sample_endpoint": "/breweries?per_page=3", "description": "Public directory of breweries by city or name."},
    # --- Media, Books & Entertainment ---
    {"name": "tvmaze", "display_name": "TVMaze Shows & Schedule API", "category": "media", "kind": "reference",
     "base_url": "https://api.tvmaze.com", "allowed_hosts": ["api.tvmaze.com"],
     "sample_endpoint": "/search/shows?q=dark", "description": "TV show metadata, episode lists, and air schedules."},
    {"name": "jikan_anime", "display_name": "Jikan (MyAnimeList) API", "category": "media", "kind": "reference",
     "base_url": "https://api.jikan.moe/v4", "allowed_hosts": ["api.jikan.moe"],
     "sample_endpoint": "/anime?q=frieren&limit=3", "description": "Anime and manga catalog, scores, and synopses."},
    {"name": "musicbrainz", "display_name": "MusicBrainz Open Music API", "category": "media", "kind": "reference",
     "base_url": "https://musicbrainz.org/ws/2", "allowed_hosts": ["musicbrainz.org"],
     "sample_endpoint": "/artist?query=daft+punk&fmt=json&limit=3", "description": "Artists, albums, tracks, and release discographies."},
    {"name": "gutendex", "display_name": "Gutendex Project Gutenberg API", "category": "media", "kind": "research",
     "base_url": "https://gutendex.com", "allowed_hosts": ["gutendex.com"],
     "sample_endpoint": "/books?search=sherlock", "description": "Public-domain Project Gutenberg eBooks and download formats."},
    {"name": "poetrydb", "display_name": "PoetryDB Literature API", "category": "media", "kind": "reference",
     "base_url": "https://poetrydb.org", "allowed_hosts": ["poetrydb.org"],
     "sample_endpoint": "/author/Shakespeare/title", "description": "Search classic poems by author, title, or line."},
    {"name": "pokeapi", "display_name": "PokéAPI REST Encyclopedia", "category": "media", "kind": "reference",
     "base_url": "https://pokeapi.co/api/v2", "allowed_hosts": ["pokeapi.co"],
     "sample_endpoint": "/pokemon/pikachu", "description": "Pokémon stats, moves, types, and evolutions."},
    {"name": "freetogame", "display_name": "FreeToGame Catalog API", "category": "media", "kind": "reference",
     "base_url": "https://www.freetogame.com/api", "allowed_hosts": ["www.freetogame.com"],
     "sample_endpoint": "/games?platform=pc", "description": "Free-to-play PC and browser games directory."},
    {"name": "cheapshark", "display_name": "CheapShark PC Game Deals API", "category": "media", "kind": "reference",
     "base_url": "https://www.cheapshark.com/api/1.0", "allowed_hosts": ["www.cheapshark.com"],
     "sample_endpoint": "/deals?pageSize=3", "description": "Live PC game store prices and discount comparisons."},
    {"name": "opentdb", "display_name": "Open Trivia Database API", "category": "media", "kind": "reference",
     "base_url": "https://opentdb.com", "allowed_hosts": ["opentdb.com"],
     "sample_endpoint": "/api.php?amount=3", "description": "Categorized trivia questions across knowledge domains."},
    {"name": "itunes_search", "display_name": "Apple iTunes Public Search", "category": "media", "kind": "reference",
     "base_url": "https://itunes.apple.com", "allowed_hosts": ["itunes.apple.com"],
     "sample_endpoint": "/search?term=inception&limit=3", "description": "Public search for podcasts, apps, albums, and movies."},
    {"name": "sunrise_geo_ip", "display_name": "ipwho.is Public IP Info", "category": "security", "kind": "network",
     "base_url": "https://ipwho.is", "allowed_hosts": ["ipwho.is"],
     "sample_endpoint": "/1.1.1.1", "description": "Public IP ASN, geolocation, and timezone lookup."},
    {"name": "timeapi_io", "display_name": "TimeAPI.io World Timezone API", "category": "reference", "kind": "reference",
     "base_url": "https://timeapi.io/api/time/current", "allowed_hosts": ["timeapi.io"],
     "sample_endpoint": "/zone?timeZone=Asia/Kolkata", "description": "Exact current local time and DST details by IANA zone."},
    # --- Additional Security & Dev Utilities ---
    {"name": "urlhaus_abusech", "display_name": "URLhaus Malware URLs (abuse.ch)", "category": "security", "kind": "security",
     "base_url": "https://urlhaus-api.abuse.ch/v1", "allowed_hosts": ["urlhaus-api.abuse.ch"],
     "sample_endpoint": "/urls/recent/limit/5/", "description": "Live feed and lookup of malicious URLs from abuse.ch."},
    {"name": "ipify", "display_name": "ipify Public IP API", "category": "security", "kind": "network",
     "base_url": "https://api.ipify.org", "allowed_hosts": ["api.ipify.org"],
     "sample_endpoint": "/?format=json", "description": "Lightweight public IPv4/IPv6 JSON endpoint."},
    {"name": "httpbin_org", "display_name": "httpbin.org HTTP Inspector", "category": "dev", "kind": "network",
     "base_url": "https://httpbin.org", "allowed_hosts": ["httpbin.org"],
     "sample_endpoint": "/get", "description": "Echo/test HTTP request headers, JSON, and status codes."},
    {"name": "carbon_intensity_uk", "display_name": "UK Grid Carbon Intensity API", "category": "science", "kind": "science",
     "base_url": "https://api.carbonintensity.org.uk", "allowed_hosts": ["api.carbonintensity.org.uk"],
     "sample_endpoint": "/intensity", "description": "Real-time and forecast UK electricity grid carbon intensity."},
    # --- Free-Tier LLM APIs (free-ai-agent-stack) ---
    {"name": "groq_openai", "display_name": "Groq Fast Inference API (Free Tier)", "category": "ai_llms", "kind": "llm",
     "base_url": "https://api.groq.com/openai/v1", "allowed_hosts": ["api.groq.com"],
     "auth_type": "bearer", "api_key_env": "GROQ_API_KEY", "vault_entry": "groq",
     "sample_endpoint": "/models", "description": "OpenAI-compatible fast LPU inference with generous free rate limits."},
    {"name": "cerebras_llm", "display_name": "Cerebras Inference API (Free Tier)", "category": "ai_llms", "kind": "llm",
     "base_url": "https://api.cerebras.ai/v1", "allowed_hosts": ["api.cerebras.ai"],
     "auth_type": "bearer", "api_key_env": "CEREBRAS_API_KEY", "vault_entry": "cerebras",
     "sample_endpoint": "/models", "description": "Ultra-fast wafer-scale OpenAI-compatible inference free tier."},
    {"name": "openrouter_free", "display_name": "OpenRouter Free Models API", "category": "ai_llms", "kind": "llm",
     "base_url": "https://openrouter.ai/api/v1", "allowed_hosts": ["openrouter.ai"],
     "auth_type": "bearer", "api_key_env": "OPENROUTER_API_KEY", "vault_entry": "openrouter",
     "sample_endpoint": "/models", "description": "Unified OpenAI-compatible gateway with :free model endpoints."},
    {"name": "google_gemini_openai", "display_name": "Google Gemini OpenAI-Compat (Free Tier)", "category": "ai_llms", "kind": "llm",
     "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "allowed_hosts": ["generativelanguage.googleapis.com"],
     "auth_type": "bearer", "api_key_env": "GEMINI_API_KEY", "vault_entry": "gemini",
     "sample_endpoint": "/models", "description": "Google AI Studio free-tier Gemini OpenAI-compatible API."},
    {"name": "nvidia_nim", "display_name": "NVIDIA NIM API (Free Credits)", "category": "ai_llms", "kind": "llm",
     "base_url": "https://integrate.api.nvidia.com/v1", "allowed_hosts": ["integrate.api.nvidia.com"],
     "auth_type": "bearer", "api_key_env": "NVIDIA_API_KEY", "vault_entry": "nvidia_nim",
     "sample_endpoint": "/models", "description": "Hosted open-weights models via NVIDIA NIM OpenAI API."},
    {"name": "mistral_api", "display_name": "Mistral La Plateforme API (Free Tier)", "category": "ai_llms", "kind": "llm",
     "base_url": "https://api.mistral.ai/v1", "allowed_hosts": ["api.mistral.ai"],
     "auth_type": "bearer", "api_key_env": "MISTRAL_API_KEY", "vault_entry": "mistral",
     "sample_endpoint": "/models", "description": "Mistral free experimental tier OpenAI-compatible endpoint."},
    {"name": "hf_inference", "display_name": "Hugging Face Serverless Inference", "category": "ai_llms", "kind": "llm",
     "base_url": "https://router.huggingface.co/v1", "allowed_hosts": ["router.huggingface.co"],
     "auth_type": "bearer", "api_key_env": "HF_TOKEN", "vault_entry": "huggingface",
     "sample_endpoint": "/models", "description": "Hugging Face Hub token-backed inference router."},
    # --- Communication & Messaging (Vault-Token / Free Self-Hosted) ---
    {"name": "ntfy_sh", "display_name": "ntfy.sh Push Notifications (Zero-Key)", "category": "communication", "kind": "communication",
     "base_url": "https://ntfy.sh", "allowed_hosts": ["ntfy.sh"], "auth_type": "none",
     "sample_endpoint": "/baxx_demo/json?poll=1", "description": "Zero-key HTTP pub-sub push notifications to phone/desktop."},
    {"name": "telegram_bot_api", "display_name": "Telegram Bot API (Free + Vault Token)", "category": "communication", "kind": "communication",
     "base_url": "https://api.telegram.org", "allowed_hosts": ["api.telegram.org"],
     "auth_type": "none", "vault_entry": "telegram_bot",
     "sample_endpoint": "/bot<TOKEN>/getMe", "description": "Send/read Telegram messages using your own bot token in SecretVault."},
    {"name": "discord_api", "display_name": "Discord REST / Webhook API", "category": "communication", "kind": "communication",
     "base_url": "https://discord.com/api/v10", "allowed_hosts": ["discord.com"],
     "auth_type": "header", "auth_param": "Authorization", "api_key_env": "DISCORD_BOT_TOKEN", "vault_entry": "discord",
     "sample_endpoint": "/users/@me", "description": "Discord channel messaging/webhooks via your SecretVault token."},
    {"name": "slack_web_api", "display_name": "Slack Web API (Vault Bot Token)", "category": "communication", "kind": "communication",
     "base_url": "https://slack.com/api", "allowed_hosts": ["slack.com"],
     "auth_type": "bearer", "api_key_env": "SLACK_BOT_TOKEN", "vault_entry": "slack",
     "sample_endpoint": "/api.test", "description": "Slack workspace channels & messages via SecretVault 'slack' token."},
    {"name": "bluesky_atproto", "display_name": "Bluesky AT Protocol Public API", "category": "communication", "kind": "communication",
     "base_url": "https://public.api.bsky.app/xrpc", "allowed_hosts": ["public.api.bsky.app"],
     "sample_endpoint": "/app.bsky.actor.getProfile?actor=bsky.app", "description": "Zero-key Bluesky public profile & feed lookups."},
    {"name": "mastodon_api", "display_name": "Mastodon Public REST API", "category": "communication", "kind": "communication",
     "base_url": "https://mastodon.social/api/v1", "allowed_hosts": ["mastodon.social"],
     "auth_type": "bearer", "vault_entry": "mastodon",
     "sample_endpoint": "/timelines/public?limit=3", "description": "Public timelines (no key) or posting (with Vault token)."},
    {"name": "resend_email", "display_name": "Resend Email API (Free Tier)", "category": "communication", "kind": "communication",
     "base_url": "https://api.resend.com", "allowed_hosts": ["api.resend.com"],
     "auth_type": "bearer", "api_key_env": "RESEND_API_KEY", "vault_entry": "resend",
     "sample_endpoint": "/domains", "description": "Developer transactional email API (free tier via Vault token)."},
)


_DIR_INDEX_CACHE: dict[str, Any] = {"sig": None, "entries": [], "tokens": {}}


def _load_cached_remote_entries(cache_path: Path | None = None) -> list[dict[str, Any]]:
    cp = cache_path or DEFAULT_PUBLIC_APIS_CACHE
    if not cp.is_file():
        return []
    try:
        raw = json.loads(cp.read_text(encoding="utf-8"))
        return [r for r in (raw.get("entries") or []) if isinstance(r, dict) and r.get("name") and r.get("base_url")]
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        return []


def _ensure_index(cache_path: Path | None = None) -> tuple[list[dict[str, Any]], dict[str, set[int]]]:
    """Build or reuse a lazy inverted keyword index over curated + cached directory entries."""
    cp = cache_path or DEFAULT_PUBLIC_APIS_CACHE
    mtime = cp.stat().st_mtime if cp.is_file() else 0.0
    sig = (str(cp), mtime, len(FREE_API_DIRECTORY))
    if _DIR_INDEX_CACHE.get("sig") == sig:
        return _DIR_INDEX_CACHE["entries"], _DIR_INDEX_CACHE["tokens"]

    merged: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for src_item in list(FREE_API_DIRECTORY) + _load_cached_remote_entries(cp):
        nm = str(src_item.get("name") or "").strip().lower()
        if not nm or nm in seen_names:
            continue
        seen_names.add(nm)
        merged.append(dict(src_item))

    tok_map: dict[str, set[int]] = {}
    for idx, item in enumerate(merged):
        hay = " ".join([
            str(item.get("name") or ""),
            str(item.get("display_name") or ""),
            str(item.get("category") or ""),
            str(item.get("description") or ""),
            str(item.get("base_url") or ""),
        ]).lower()
        for tok in set(re.findall(r"[a-z0-9]{2,}", hay)):
            tok_map.setdefault(tok, set()).add(idx)

    _DIR_INDEX_CACHE["sig"] = sig
    _DIR_INDEX_CACHE["entries"] = merged
    _DIR_INDEX_CACHE["tokens"] = tok_map
    return merged, tok_map


def parse_public_apis_markdown(md_text: str, *, max_entries: int = 1200) -> list[dict[str, Any]]:
    """Parse public-apis README.md markdown tables into normalized zero/free HTTPS directory presets."""
    out: list[dict[str, Any]] = []
    cur_cat = "general"
    seen: set[str] = set()
    for line in (md_text or "").splitlines():
        s = line.strip()
        if s.startswith("### "):
            raw_c = s[4:].strip().lower()
            cur_cat = re.sub(r"[^a-z0-9]+", "_", raw_c).strip("_") or "general"
            continue
        if not s.startswith("|") or "|---" in s:
            continue
        cols = [c.strip() for c in s.strip("|").split("|")]
        if len(cols) < 4:
            continue
        m_link = re.match(r"\[([^\]]+)\]\((https://[^)\s]+)\)", cols[0])
        if not m_link:
            continue
        title, url = m_link.group(1).strip(), m_link.group(2).strip().rstrip("/")
        desc = cols[1].strip()
        auth_col = cols[2].strip().lower().strip("`")
        https_col = cols[3].strip().lower()
        if https_col not in ("yes", "true", "✓"):
            continue
        if auth_col not in ("no", "apikey"):
            continue
        host = (urlparse(url).hostname or "").lower()
        if not host:
            continue
        slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:36]
        if not slug or slug in seen:
            continue
        seen.add(slug)
        out.append({
            "name": f"pub_{slug}",
            "display_name": title,
            "category": cur_cat,
            "kind": "research" if auth_col == "no" else "rest",
            "base_url": url,
            "allowed_hosts": [host],
            "auth_type": "none" if auth_col == "no" else "header",
            "sample_endpoint": "",
            "description": f"[{cols[2].strip() or 'No'} auth] {desc[:180]}",
        })
        if len(out) >= max_entries:
            break
    return out


def sync_public_apis_cache(
    cache_path: Path | None = None,
    *,
    source_url: str = PUBLIC_APIS_README_URL,
) -> dict[str, Any]:
    """Fetch public-apis README.md via SSRF check and write deduplicated JSON index atomically (0600)."""
    safe_u = validate_public_url(source_url)
    req = Request(safe_u, headers={"User-Agent": "Baxx-WebAPI-Sync/4.0"})
    with urlopen(req, timeout=15.0) as resp:
        raw = resp.read(2_500_000).decode("utf-8", errors="replace")
    entries = parse_public_apis_markdown(raw)
    cp = cache_path or DEFAULT_PUBLIC_APIS_CACHE
    cp.parent.mkdir(parents=True, exist_ok=True)
    tmp = cp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"source": safe_u, "count": len(entries), "entries": entries}, indent=2), encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(cp)
    _DIR_INDEX_CACHE["sig"] = None
    return {"ok": True, "synced_count": len(entries), "cache_path": str(cp)}


def get_directory_categories(cache_path: Path | None = None) -> list[str]:
    """Return sorted distinct category names in the curated + synced Free API Directory."""
    entries, _ = _ensure_index(cache_path=cache_path)
    return sorted({str(item.get("category") or "general") for item in entries})


def search_free_api_directory(
    query: str = "",
    category: str = "",
    *,
    cache_path: Path | None = None,
    limit: int = 120,
) -> list[dict[str, Any]]:
    """Fast O(k) indexed search across curated + optional synced public-apis entries."""
    entries, tok_map = _ensure_index(cache_path=cache_path)
    q = " ".join((query or "").lower().split())
    cat = (category or "").strip().lower()

    if q:
        q_tokens = re.findall(r"[a-z0-9]{2,}", q)
        if q_tokens:
            cand_sets = [tok_map.get(t, set()) for t in q_tokens]
            cand_indices = sorted(set.intersection(*cand_sets)) if cand_sets else []
            # Fall back to partial substring match over union if exact token wasn't split
            if not cand_indices:
                cand_indices = [
                    i for i, item in enumerate(entries)
                    if q in " ".join([
                        str(item.get("name") or ""),
                        str(item.get("display_name") or ""),
                        str(item.get("category") or ""),
                        str(item.get("description") or ""),
                        str(item.get("base_url") or ""),
                    ]).lower()
                ]
        else:
            cand_indices = list(range(len(entries)))
    else:
        cand_indices = list(range(len(entries)))

    out: list[dict[str, Any]] = []
    for idx in cand_indices:
        item = entries[idx]
        if cat and str(item.get("category") or "").lower() != cat:
            continue
        out.append(dict(item))
        if len(out) >= limit:
            break
    return out


def get_directory_preset(name: str, *, cache_path: Path | None = None) -> dict[str, Any] | None:
    """Return a copy of the directory preset matching name (case-insensitive)."""
    entries, _ = _ensure_index(cache_path=cache_path)
    key = (name or "").strip().lower()
    for item in entries:
        if str(item.get("name") or "").lower() == key:
            return dict(item)
    return None
