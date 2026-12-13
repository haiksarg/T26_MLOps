# Runbook Housing Price API

Область — локальный stack команды №4. Сохраните время, модель и запрос PromQL перед изменениями.

## HousingPriceServiceDown

1. Откройте targets и запрос `up{job="housing-price-api"}`. Запишите состояние и last error.
2. Выполните `docker compose -f compose.yaml -f compose.observability.yaml ps -a`.
   Если остановлен только `app`, проверьте его логи и убедитесь, что остановка ожидаема.
3. Запустите только `app` командой `docker compose -f compose.yaml -f compose.observability.yaml start app`.
4. Подтвердите `/readyz` с кодом 200, `up=1`, отсутствие активного alert и успешный smoke prediction.
