# Карточка ЛР10 — Айк Саргсян

- **Студент:** Саргсян Айк Андраникович, Т26УПМО-Т.МО41, команда №4, `@haiksarg`.
- **Задача:** [#93](https://github.com/haiksarg/T26_MLOps/issues/93), [PR #94](https://github.com/haiksarg/T26_MLOps/pull/94), плановый тег `lr10-v1`.
- **Роль:** регистрация, signature, exact/alias loading и CI smoke. В ЛР9 отвечал за обучение и Prefect flow.
- **Критерий:** две независимо обученные версии загружаются по exact URI и candidate alias. Повторный register использует существующую версию. Повреждённый bundle отклоняется до регистрации.
- **Код:** [Registry CLI](../../src/housing_price/registry.py), [SQLite smoke](../../scripts/registry_smoke.py), [тесты gate и manifest](../../tests/registry/test_registry_policy.py).
- **Модель:** `team-04-housing-price-regressor`. Исходный Git SHA двух Prefect запусков `3d042e8e9ba6100b22adf403590619711abc463b`. Registry CLI проверен на `e294a63`.
- **Версия 1:** 10 деревьев, MAE 53722.5, MLflow run `4f252bbf438d481bb5a59de56424beec`, Prefect run `5f040240-a31c-47c8-a980-ed3e09fe4566`. [Регистрация версии 1](lr10-haiksarg/candidate-a.json)
- **Версия 2:** 20 деревьев, MAE 54770.0, MLflow run `e0a05a0fc1d8453aa84123b35ddf7fe9`, Prefect run `07cc6232-29e1-4258-90ba-0a73f24717ec`. [Регистрация версии 2](lr10-haiksarg/candidate-b.json)
- **Индивидуальный отказ:** изменена копия bundle B. CLI вернул код 1 из-за несовпадения SHA256. Число версий осталось 2, локальный тестовый champion остался 2. [Отчёт отказа](lr10-haiksarg/rejected-bundle.json)
- **Решение и риск:** сохраняются signature и синтетический input example. Exact URI фиксирует проверенную версию, alias позволяет выбирать актуальную. При promotion номер reviewed version сравнивается с alias повторно.
- **Проверка цикла:** promotion и rollback воспроизведены в отдельной тестовой SQLite с демонстрационным reviewer. Одобрение командного выпуска будет подтверждено отдельным участником.
- **Использование ИИ:** Codex реализовал регистрацию и подготовил карточку. Проверки подтверждены логами Prefect, чтением SQLite Registry, отчётами CLI и pytest.
