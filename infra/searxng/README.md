# Local SearXNG for Baxx

Runs a localhost-only SearXNG meta-search instance with JSON API enabled for `BAXX_SEARXNG_URL`.

## Start
```bash
cd /home/mohith/Project/Baxx/infra/searxng
docker compose up -d
```

## Enable in Baxx
```bash
export BAXX_SEARXNG_URL=http://127.0.0.1:8888
```
Verify:
```bash
curl -s "http://127.0.0.1:8888/search?q=python&format=json" | head -c 300
```
