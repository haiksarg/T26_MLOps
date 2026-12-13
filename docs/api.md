# Контракт HTTP API (ЛР7)

Сервис `Housing Price API` версии **0.3.0** (`src/housing_price/api.py`) прогнозирует медианную стоимость
дома в районе Калифорнии. Контракт задают Pydantic-модели. FastAPI строит из них OpenAPI-схему
(`/openapi.json`, `/docs`), а тесты `tests/api/` проверяют ее поведение.

## Адаптация задания

Задание ЛР7 написано для классификации задержек рейсов. Наш проект — регрессия стоимости жилья.

| В задании | У нас |
|---|---|
| request: `dep_hour`, `is_weekend` | 9 признаков района (`PredictionRequest`); границы — из `data/contract.json` |
| признаки будущего: `actual_delay`, `ArrDelay` | цель `median_house_value` в request запрещена, ответ 422 |
| response: `delay_probability`, `delayed`, `threshold` | `predicted_value`: стоимость в USD, конечное число больше 0 |
| `model_version` вида `0.2.0` | `random_forest-seed42-data8a3727f4`: вариант, seed и SHA-256 данных из bundle |
| `hour_out_of_range` | `housing_median_age=53` (источник обрезает возраст на 52) |

## Endpoints

| Метод и путь | Назначение | Успех | Ошибки |
|---|---|---:|---|
| `GET /healthz` | процесс отвечает, прогноз не выполняется | 200 | — |
| `GET /readyz` | модель загружена | 200 | 503 `not_ready` |
| `POST /predict` | прогноз для одного района | 200 | 422 `validation_error`, 503 `not_ready`, 500 `internal_error` |
| `GET /metrics` | технические метрики в формате Prometheus | 200 | — |
| `GET /openapi.json` | машиночитаемый контракт | 200 | — |
| `GET /docs` | Swagger UI | 200 | — |

Неизвестный путь возвращает 404 `not_found`, неверный метод — 405 `method_not_allowed`.
Оба ответа идут в формате `ErrorResponse`.

## Жизненный цикл модели

Модель загружается один раз в lifespan, до начала обслуживания запросов. Путь задает
`MODEL_PATH` (по умолчанию `models/model.joblib`). Каждый запрос использует уже загруженный
bundle; для загрузки другой модели нужен перезапуск процесса.

| Файл модели | Запуск и HTTP-ответы | Что видит healthcheck Compose |
|---|---|---|
| корректный bundle | процесс запускается, `/healthz` и `/readyz` — 200, `/predict` выполняет прогноз | `/readyz` — 200, контейнер становится `healthy` |
| отсутствует | процесс запускается с предупреждением в логе; `/healthz` — 200, `/readyz` и `/predict` — 503 `not_ready` | `/readyz` — 503, после неуспешных проверок контейнер становится `unhealthy` |
| существует, но поврежден, пуст или имеет чужой формат | причина записывается в ERROR-лог, `BundleError` прерывает lifespan до обслуживания запросов; Uvicorn завершает запуск с кодом 3 | процесс завершается; контейнер имеет состояние `exited`, HTTP-ответа от него нет |

В ответах 503 `request_id` совпадает с `X-Request-ID`. Причина повреждения и путь к файлу
остаются в логе запуска. Повторная попытка HTTP-запроса не исправит поврежденный артефакт:
нужно восстановить модель и перезапустить сервис.

## Request: `PredictionRequest`

```json
{
  "longitude": -122.23, "latitude": 37.88, "housing_median_age": 41,
  "total_rooms": 880, "total_bedrooms": 129, "population": 322, "households": 126,
  "median_income": 8.3252, "ocean_proximity": "NEAR BAY"
}
```

- Все 9 полей обязательны. `total_bedrooms` может быть `null`: в источнике 207 пропусков, модель их импутирует.
- `strict`: строка `"41"`, `true` и `41.0` в целом поле дают 422. Строка в дробном поле тоже дает 422. Целое число в дробном поле допустимо: это не потеря информации.
- `extra="forbid"`: неизвестные поля дают 422. Это защищает от признаков, которых нет на момент прогноза, — прежде всего от цели `median_house_value`.
- NaN и бесконечность не принимаются.

Строгость — решение контракта. Если клиенту понадобится конверсия, ее нужно ввести явно, описать здесь и покрыть тестом.

## Response: `PredictionResponse`

```json
{"predicted_value": 446816.71, "model_version": "random_forest-seed42-data8a3727f4", "request_id": "lr7-demo"}
```

Инварианты:

- `predicted_value` конечно и больше 0. Иначе сервис отвечает 500, а не 200 с бессмысленным числом.
- `model_version` берется из bundle. Переменная `MODEL_VERSION` переопределяет его.
- `request_id` не пустой и совпадает с заголовком `X-Request-ID`.

Ответ не содержит объекта модели, путей файловой системы и входных данных.

## Ошибки: `ErrorResponse`

```json
{
  "error_code": "validation_error",
  "message": "Запрос не соответствует контракту",
  "request_id": "lr7-demo",
  "details": [{"location": ["body", "housing_median_age"], "message": "Input should be less than or equal to 52", "error_type": "less_than_equal"}]
}
```

| Status | `error_code` | Когда |
|---:|---|---|
| 200 | — | запрос выполнен по контракту |
| 404 | `not_found` | endpoint не существует |
| 405 | `method_not_allowed` | метод не поддерживается |
| 422 | `validation_error` | JSON не соответствует схеме или это не JSON-объект |
| 500 | `internal_error` | необработанная ошибка; считается дефектом. Stack trace пишется только в лог |
| 503 | `not_ready` | процесс жив, модель не загружена |

Стабильные поля ответа: status, `error_code`, `location`, `error_type`. Текст `message` в `details` берется
из Pydantic и может меняться, поэтому тесты его не сравнивают. Ответ 200 с полем ошибки не используется.

## Request ID

- Middleware принимает `X-Request-ID` из 1–64 символов `A–Z a–z 0–9 . _ : -`. Иначе создает UUID. В заголовок не должны попадать payload, токены и персональные данные.
- Значение возвращается в заголовке каждого ответа. В JSON `/predict` и всех ошибок оно также есть в поле `request_id`.
- Тот же ID пишется в лог необработанной ошибки. По нему связываются симптом у клиента, лог и метрика.

```bash
curl -i -X POST http://127.0.0.1:8080/predict -H 'Content-Type: application/json' \
  -H 'X-Request-ID: student-case-1' \
  -d '{"longitude":-122.23,"latitude":37.88,"housing_median_age":41,"total_rooms":880,"total_bedrooms":129,"population":322,"households":126,"median_income":8.3252,"ocean_proximity":"NEAR BAY"}'
```

## Метрики

`GET /metrics` возвращает текст в формате Prometheus без внешних зависимостей:

- `http_requests_total{method,route,status}`. Неизвестные маршруты сведены в `unmatched`.
- `http_request_duration_seconds` — histogram по методу и шаблону маршрута.
- `prediction_outcomes_total{outcome,model_version}` — исходы прогнозов.
- `model_info{model_name,model_version,source_commit}` — активная модель.
- `housing_api_model_ready` — 1, если модель загружена.

Запросы к самому `/metrics` не учитываются. Метрики хранятся в памяти процесса и обнуляются при перезапуске.

## Совместимость изменений

| Изменение | Совместимо? | Действие |
|---|---|---|
| добавить необязательное поле ответа | да, если клиент игнорирует неизвестные поля | обновить схему и тесты |
| удалить или переименовать поле ответа (`predicted_value`) | нет | новая версия API или период миграции |
| сузить диапазон (`housing_median_age` до 50) | нет для прежних клиентов | согласовать переход |
| добавить обязательное поле request | нет | версия API и период миграции |
| сделать обязательное поле необязательным | да | обновить схему |
| добавить категорию `ocean_proximity` | да для клиентов, нет для модели | переобучение и новая версия модели |
| добавить новый endpoint (`/metrics`) | да | описать здесь |
| изменить смысл поля (USD → тысячи USD) | нет | новое имя поля или версия API |
| разрешить неявную конверсию `"41"` → 41 | формально да, но скрывает ошибки клиентов | только явным решением с тестом |
| изменить `error_code` | нет: клиенты ветвятся по нему | новая версия API |
| завершать старт при поврежденной модели вместо прежнего 503 | меняется поведение запуска; HTTP-контракт исправной и отсутствующей модели сохраняется | учитывать `exited` при развертывании, восстановить артефакт и перезапустить процесс |

Совместимость определяется поведением клиентов, а не тем, что сервер запускается.

## Риски

| Риск | Контракт | Проверка |
|---|---|---|
| клиент передает цель или признак будущего | `extra="forbid"` | `tests/api/test_contract.py::test_invalid_request_returns_422[target_in_request]` |
| тип молча преобразован | `strict=True` | `test_invalid_request_returns_422[string_instead_of_int]` |
| ответ незаметно изменился | `response_model` и OpenAPI | `test_valid_request_returns_full_response`, проверка схемы OpenAPI |
| файла модели нет | процесс жив, readiness и predict — 503 `not_ready` | `tests/api/test_readiness.py::test_missing_model_is_not_ready` |
| файл модели поврежден или несовместим | ERROR с причиной, запуск прекращается через `BundleError` | `tests/api/test_readiness.py::test_broken_model_stops_startup` |
| ошибку нельзя найти в логах | request ID в header и body | `test_valid_request_id_is_echoed`, `assert_error` во всех тестах ошибок |
| клиент зависит от текста ошибки | стабильный `error_code` | тесты сравнивают `error_code` и `error_type`, а не `message` |
| внутренности утекают в ответ | 500 `internal_error` без stack trace | `test_internal_error_returns_500_without_internals` |
| модель вернула NaN или 0 | инвариант `predicted_value > 0` | `test_invalid_prediction_is_not_returned_as_success` |

## Проверка

```bash
python -m pytest -q tests/api
MODEL_PATH=models/model.joblib uvicorn housing_price.api:app --port 8080
```

Для контейнера — команды из [docs/container.md](container.md).
