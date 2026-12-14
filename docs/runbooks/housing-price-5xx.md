# Runbook: ответы 5xx на POST /predict

Область — локальный stack команды №4. Общая остановка API описана в
[runbook API](housing-price-api.md). Здесь — диагностика серверных ошибок, когда API
жив и отвечает, но часть запросов к `/predict` заканчивается кодом 500.

## HousingPriceHigh5xxRatio

Условие: доля ответов 5xx среди всех `POST /predict` выше 5% на окне 5 минут и держится 2 минуты
(`monitoring/prometheus/alert-5xx.yml`). Ответы 422 в числитель не входят: это ошибка клиента,
а не сервиса. Если растёт только 422, alert не срабатывает; проверьте клиента, а не API.

1. **Зафиксируйте состояние.** Запишите время и результат запросов в Prometheus:
   - `ALERTS{alertname="HousingPriceHigh5xxRatio"}` — состояние pending или firing;
   - `sum by (status) (rate(http_requests_total{route="/predict"}[5m]))` — какие коды растут;
   - `model_info` — какая модель активна (имя, версия, source commit).
2. **Отделите 500 от 503 и 422.** Ответ 503 с `error_code: not_ready` означает, что модель не
   загружена (`/readyz` вернёт 503, см. runbook API). Ответ 500 с `error_code: internal_error`
   — необработанная ошибка при предсказании.
3. **Возьмите request ID неудачного запроса.** Он приходит в заголовке `X-Request-ID` и в поле
   `request_id` тела ответа. Если запрос вашего клиента, используйте его ID; иначе возьмите
   любую строку лога из шага 4.
4. **Найдите строку лога по request ID.**

   ```bash
   docker compose -f compose.yaml -f compose.observability.yaml logs app --no-log-prefix | grep '"status": 500'
   docker compose -f compose.yaml -f compose.observability.yaml logs app --no-log-prefix | grep "<request-id>"
   ```

   В JSON-строке `http_request` проверьте `status`, `route`, `model_version` и `source_commit`.
   Рядом стоит строка `необработанная ошибка: <ТипИсключения>, request_id=<id>`. Текст
   исключения, тело запроса, признаки и заголовки авторизации в лог не попадают, поэтому
   по логу виден только тип ошибки. Если не хватает, воспроизведите запрос локально с тем же
   payload в отдельном окружении, не в общем логе.
5. **Определите причину по тому, что изменилось.**
   - 500 начались сразу после смены модели: сравните `model_version` и `source_commit` в логе
     со значениями принятого release manifest (ЛР10). Откат: `python -m housing_price.registry
     rollback` на предыдущий выпущенный exact version, затем пересоберите bundle через
     `scripts/export_registry_bundle.py` и перезапустите `app`.
   - 500 не связаны с моделью: смотрите тип исключения и последние изменения кода `api.py`
     или зависимостей (`git log -5`).
6. **Восстановите сервис** (откат модели или кода, перезапуск `app` командой
   `docker compose -f compose.yaml -f compose.observability.yaml up -d app`).
7. **Подтвердите восстановление.** `/readyz` отвечает 200, `POST /predict` с корректным
   запросом отвечает 200, `rate` ошибок на `/predict` равен нулю. Alert исчезнет сам, когда
   5xx выйдут из окна 5 минут; не переписывайте правило, чтобы его погасить.

Сохраните в карточке: время, PromQL, request ID, строку лога и итоговое состояние alert.
