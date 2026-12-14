# Runbook: модель API не готова

Область — локальный stack команды №4. Перед изменениями сохраните время, модель и результат запросов PromQL.

## HousingPriceModelNotReady

Alert срабатывает, когда `housing_api_model_ready{job="housing-price-api"} == 0` держится 1 минуту: процесс API отвечает и отдаёт метрики, но bundle модели не загружен, поэтому `/readyz` и `/predict` отвечают 503. Если не отвечает сам API, срабатывает `HousingPriceServiceDown` ([runbook](housing-price-api.md#housingpriceservicedown)).

1. Проверьте `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/readyz`: ожидается 503. Запишите `housing_api_model_ready`, `up{job="housing-price-api"}` (должен быть 1) и рост `prediction_outcomes_total{outcome="not_ready"}`.
2. Найдите причину в логах приложения: `docker compose -f compose.yaml -f compose.observability.yaml logs --no-color app`. Типичные причины — неверный `MODEL_PATH`, не смонтирован `RELEASE_BUNDLE` или bundle не прошёл проверку формата.
3. Проверьте фактический путь: `docker compose -f compose.yaml -f compose.observability.yaml config` (секция `app.environment.MODEL_PATH` и `volumes`). Ожидаемое значение — `/app/models/model.joblib`.
4. Исправьте путь или bundle и пересоздайте только `app`: `docker compose -f compose.yaml -f compose.observability.yaml up -d --no-deps --force-recreate app`. Если запуск шёл с `compose.release.yaml`, добавьте его в оба вызова.
5. Подтвердите восстановление: `/readyz` отвечает 200, `housing_api_model_ready` равен 1, alert перешёл в resolved, smoke `POST /predict` даёт 200, а в Grafana на панели «Active model» видна ожидаемая версия.
