# Карточка ЛР11 — Айк Саргсян

- **Студент:** Саргсян Айк Андраникович, Т26УПМО-Т.МО41, команда №4, `@haiksarg`.
- **Задача:** [#101](https://github.com/haiksarg/T26_MLOps/issues/101), [PR #102](https://github.com/haiksarg/T26_MLOps/pull/102), проверенный коммит `f22f550`, плановый тег `lr11-v1`.
- **Роль:** метрики API, Prometheus, нагрузка и Down. В ЛР10 отвечал за регистрацию модели.
- **Артефакты:** [метрики](../../src/housing_price/observability.py), [настройки Prometheus](../../monitoring/prometheus/prometheus.yml), [нагрузка](../../scripts/observability_load.py), [runbook](../runbooks/housing-price-api.md).
- **Командный baseline:** `--requests 200 --invalid-every 10 --student-id team-baseline`. Ожидалось и получено 180×200 и 20×422, client p95 22.98 мс. [JSON](lr11-haiksarg/team-baseline.json)
- **Личный профиль:** `--requests 60 --invalid-every 6 --student-id haiksarg`. Ожидалось и получено 50×200 и 10×422, client p95 21.42 мс. [JSON](lr11-haiksarg/haiksarg.json)
- **PromQL:** rate для `/predict` по окну 5 минут составил 0.96 запроса/с, server p95 по buckets — 24.51 мс. [Запросы и фактические ответы](lr11-haiksarg/signals.json)
- **Корреляция:** `lr11-haiksarg-0001` вернул версию 1. Имя `team-04-housing-price-regressor`, версия 1 и SHA совпали в `model_info`, JSON-логе и manifest. Загружена exact version из отдельной демонстрационной SQLite Registry, созданной по процедуре ЛР10. [Manifest демонстрации](lr11-haiksarg/demo-release.json)
- **Инцидент:** остановлен только процесс Uvicorn, Prometheus остался запущен. `up=0`, pending в 14:53:16 МСК, firing в 14:54:16. После запуска API alert исчез в 14:54:21, `up=1`, readiness и прогноз вернули 200. [Хронология](lr11-haiksarg/incident.json)
- **Решение и риск:** отдельный Prometheus registry приложения, route template и фиксированные методы. Два разных request ID попадают в одну series. ID остаётся в JSON-логе. Порог 500 мс соответствует явному bucket.
- **Использование ИИ:** Codex реализовал часть Айка и собрал проверки. Результаты подтверждены Prometheus HTTP API, журналом Uvicorn и отчётами нагрузки.
