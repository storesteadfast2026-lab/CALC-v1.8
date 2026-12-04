# Django security and WAN review — 3 December 2026

## Scope and evidence

Read-only assessment of the three Django conditions in the requested action list, plus available evidence for the Internode maintenance preparation. No dependency changes, deployment, database writes, cache clearing or network failover were performed.

Repository: `C:\Docker-Projects\Calc-v1.8`, branch `main`, HEAD `6bf91ffc8437100600fe7ac070fda80e28011594`. Existing working-tree changes were preserved. The latest handoff read was `docs/handoff/daily/HANDOFF_2026-11-27_0954.md`; its older commit and release are not evidence of today's deployed state.

## Django runtime version

- Repository dependency: `requirements.txt` pins `Django==5.1.4`.
- Observed local runtime: `docker exec calc-v18-web-1 python -m django --version` returned `5.1.4`.
- Production runtime: **unconfirmed**. A read-only SSH attempt to `fabian@10.245.52.219` failed with `Permission denied (publickey)` before the remote diagnostic ran. No SSH keys were changed. The local runtime and dependency pin must not be presented as a production observation.
- To complete the production inventory, run this in the existing server terminal and retain the output:

```sh
docker exec steadfastfreight-038dc4c6 python -m django --version
docker exec steadfastfreight-038dc4c6-ftp-scheduler python -m django --version
```

Django lists 5.1 as unsupported since 3 December 2025. The 2 December 2026 advisory publishes fixes in 5.2.20 LTS, 6.0.11 and 6.1.4. A tested move to 5.2.20 LTS is the nearest supported release line to assess; no update was made during this review. The advisory does not establish vulnerability status for unsupported 5.1.

Sources: [Django supported and unsupported versions](https://www.djangoproject.com/download/), [official security advisory](https://www.djangoproject.com/weblog/2026/dec/02/security-releases/).

## Query conditions — CVE-2026-132092

Reviewed 301 Python files under `app` using text searches and Python AST parsing, with Graphify used to locate query/cache components.

- No `__range` usages found, including the more-than-two-values condition.
- No custom bilateral transforms, lookup registrations or explicit `KeyTransform` usages found.
- AST inspection found no string containing both `%` and `__`. No percent aliases were found in the reviewed query alias calls.
- The ordinary `__in` calls use model fields/relations. No bilateral transform chain was identified.
- Reviewed query aliases: migration `0007_one_current_freight_calculator.py` uses `total`; `product_availability.py` uses `count` and `max_pk`.
- The one dynamic `filter(**...)` call found, `postcodes_apply.py:80`, obtains its key from model relation metadata (`field.attname`), rather than request-supplied query names.
- Local runtime model-field lookup inspection found no registered bilateral lookups.

Conclusion: the specified application-level prerequisites were not identified in the checked source or local model registry. This is not a proof of production safety or a substitute for updating an unsupported framework. Production code and installed third-party components were not exhaustively inspected.

## GeoDjango — CVE-2026-124827

No `RasterField`, `GDALRaster` or `django.contrib.gis` usage was found in the reviewed application/configuration. The local running application reports `django.db.backends.postgresql`, no installed `django.contrib.gis`, and no model fields of type `RasterField`.

Conclusion: the required PostGIS RasterField path accepting untrusted raster definitions was not identified locally. PostgreSQL alone does not establish PostGIS raster use. Production remains unverified.

## Response caching — CVE-2026-125673

No `cache_page`, `UpdateCacheMiddleware` or `FetchFromCacheMiddleware` was found in application Python code. No explicit `CACHES` configuration was found in the checked settings. Local effective settings report `django.core.cache.backends.locmem.LocMemCache` and no cache middleware.

The application does use the low-level cache API in `app/apps/imports/services/product_availability.py:91,157`, storing product notice data under a product-specific key for 300 seconds. That is data caching; the affected response-caching mechanism was not identified.

No caches were cleared. If production inspection identifies affected response caching, invalidate those caches **after** the framework update, as instructed by the official advisory; updating alone does not invalidate existing cached responses.

## Internode and backup WAN — separate check

The connected email “Steadfast security & operations — 3 December 2026” cites [Internode advisory #24215](https://advisories.internode.on.net/item/24215/) and reports nationwide NBN maintenance on 9 December, 00:30–06:30 Adelaide, with disconnections up to three minutes. The provider page could not be fetched during this review, so those details are recorded as email evidence, not independently verified provider content.

No Internode/NBN service inventory or backup-WAN failover evidence was found in repository Markdown/text documentation. A connected Gmail search found the operations bulletin but no separate Internode service records. The bulletin itself says circuit applicability needs a local check.

Still required before 9 December:

1. Identify each site/circuit and confirm its service type from the contract, invoice or provider portal.
2. Identify the backup carrier and access path, including whether it shares the same NBN dependency.
3. Review or perform a controlled failover test covering VPN reconnection, email send/receive, and freight platform/API connectivity. Check public-IP restrictions and VPN routing on the backup path. Keep test results; carrier availability alone does not demonstrate application continuity.

No router change or disruptive failover was attempted. Service details and previous test evidence were requested from the user.
