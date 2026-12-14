# ЛР11 — наблюдаемость API цены жилья

## Локальный запуск

Из корня репозитория подготовьте исходные данные для сборки согласно
[инструкции контейнера](../container.md), скопируйте `.env.example` в `.env`
и выполните:

```bash
docker compose -f compose.yaml -f compose.observability.yaml up --build -d
docker compose -f compose.yaml -f compose.observability.yaml ps
python scripts/observability_load.py --requests 200 --invalid-every 10 --student-id team-baseline --output reports/observability/lr11-team-baseline.json
```

API доступен на `127.0.0.1:8080`, Prometheus — на `127.0.0.1:9090`.
Откройте **Status → Target health**, проверьте `housing-price-api` в состоянии UP.
Эта конфигурация запускает локальную модель. Для точной версии из MLflow
используйте следующий раздел.

## Точная модель из ЛР10

Сначала запустите Registry с принятым manifest и соответствующей базой ЛР10.
Экспорт проверяет MLflow run ID, source commit, data hash и статус exact version.
Используйте доверенный локальный Registry. Укажите путь к выходному bundle в
`RELEASE_BUNDLE` в `.env`; для контейнера файл должен быть доступен для чтения.

```bash
python scripts/export_registry_bundle.py --tracking-uri http://127.0.0.1:5000 --manifest reports/registry/lr10-release-b.json --output models/lr11-release.joblib
docker compose -f compose.yaml -f compose.observability.yaml -f compose.release.yaml up --build -d
```

В метрике `model_info`, JSON-логе и ответе API идентификаторы берутся из
release identity экспортированного bundle. `SOURCE_COMMIT` по-прежнему описывает образ Docker.

## Проверки

- `sum by (route) (rate(http_requests_total[5m]))` — запросы в секунду по маршруту.
- `sum(rate(http_requests_total{route="/predict",status=~"5.."}[5m])) / clamp_min(sum(rate(http_requests_total{route="/predict"}[5m])), 0.001)` — доля серверных ошибок на predict. 422 можно посмотреть отдельно.
- `histogram_quantile(0.95, sum by (route, le) (rate(http_request_duration_seconds_bucket[5m])))` — p95 по маршруту.
- `prediction_outcomes_total` — success, invalid, not_ready и error по версии.
- `model_info` — активная модель. `up{job="housing-price-api"}` — доступность scrape.

Скрипт нагрузки отправляет не больше 300 последовательных запросов на loopback.
В отчёте client timings, в Prometheus — server timings по buckets.

## Grafana

В `.env` задайте `GRAFANA_ADMIN_PASSWORD` — без него `docker compose` не запустит стек.
Grafana OSS 13.2.4 доступна на `127.0.0.1:3000` (пользователь `admin`). Источник данных
Prometheus и dashboard **Housing Price API — team 04** в папке **Team 04** подключаются из
`monitoring/grafana/provisioning` при старте, ручная настройка не нужна. Панели: request rate,
доля 5xx на `/predict`, p95 по маршруту, исходы предсказаний по версии модели, `up` и `model_info`;
все окна `rate` — 1m.

Alert `HousingPriceModelNotReady` (`monitoring/prometheus/alert-readiness.yml`) срабатывает,
когда API отвечает, но модель не загружена дольше минуты.

[Runbook](../runbooks/housing-price-api.md) описывает остановку и восстановление API,
[runbook readiness](../runbooks/housing-price-readiness.md) — неготовую модель.
[Шаблон карточки](../evidence/lr11-evidence-card.md).
