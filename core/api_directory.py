"""Searchable on-demand catalog of curated zero-key public APIs (installable per account)."""

from __future__ import annotations

from typing import Any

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
     "base_url": "https://rdap.org", "allowed_hosts": ["rdap.org"],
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
     "sample_endpoint": "/alerts/active?limit=3", "description": "Official US forecasts and severe weather alerts."},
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
     "sample_endpoint": "/search?q=sunflowers", "description": "Public-domain artworks and museum object metadata."},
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
)


def get_directory_categories() -> list[str]:
    """Return sorted distinct category names in the curated Free API Directory."""
    return sorted({str(item.get("category") or "general") for item in FREE_API_DIRECTORY})


def search_free_api_directory(query: str = "", category: str = "") -> list[dict[str, Any]]:
    """Filter FREE_API_DIRECTORY entries by search query and optional category."""
    q = " ".join((query or "").lower().split())
    cat = (category or "").strip().lower()
    out: list[dict[str, Any]] = []
    for item in FREE_API_DIRECTORY:
        if cat and str(item.get("category") or "").lower() != cat:
            continue
        if q:
            hay = " ".join([
                str(item.get("name") or ""),
                str(item.get("display_name") or ""),
                str(item.get("category") or ""),
                str(item.get("description") or ""),
                str(item.get("base_url") or ""),
            ]).lower()
            if q not in hay:
                continue
        out.append(dict(item))
    return out


def get_directory_preset(name: str) -> dict[str, Any] | None:
    """Return a copy of the directory preset matching name (case-insensitive)."""
    key = (name or "").strip().lower()
    for item in FREE_API_DIRECTORY:
        if str(item.get("name") or "").lower() == key:
            return dict(item)
    return None
