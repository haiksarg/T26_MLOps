"""Общие fixtures: каждый тест получает новое состояние и пишет файлы только в tmp_path."""

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path

import joblib
import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def sample_path() -> Path:
    """Эталонный образец. Тесты его только читают."""
    return ROOT / "data" / "housing_sample.csv"


@pytest.fixture
def contract_path() -> Path:
    return ROOT / "data" / "contract.json"


@pytest.fixture
def valid_frame(sample_path: Path) -> pd.DataFrame:
    """Новая копия корректного образца: 40 строк, проходит контракт."""
    return pd.read_csv(sample_path)


@pytest.fixture
def pipeline_frame(valid_frame: pd.DataFrame) -> pd.DataFrame:
    """Корректный набор для обучения: 120 разных строк.

    В образце в первом интервале дохода одна строка, для стратификации этого мало.
    total_rooms меняется, чтобы копии не стали полными дубликатами (их запрещает контракт).
    """
    copies = []
    for shift in range(3):
        copy = valid_frame.copy()
        copy["total_rooms"] = copy["total_rooms"] + shift
        copies.append(copy)
    return pd.concat(copies, ignore_index=True)


@pytest.fixture
def csv_factory(tmp_path: Path) -> Callable[..., Path]:
    """Записать DataFrame в CSV внутри tmp_path и вернуть путь."""

    def write(frame: pd.DataFrame, name: str = "input.csv") -> Path:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(path, index=False, lineterminator="\n")
        return path

    return write


@pytest.fixture
def params() -> dict:
    """Параметры проекта с маленьким лесом и baseline: быстро и без зависимости от params.yaml."""
    config = yaml.safe_load((ROOT / "params.yaml").read_text(encoding="utf-8"))
    config["train"] = {
        "model": "median_baseline",
        "seed": 42,
        "rf_n_estimators": 5,
        "rf_max_depth": 3,
    }
    return config


@pytest.fixture
def bundle_path(tmp_path: Path, pipeline_frame: pd.DataFrame, params: dict) -> Path:
    """Файл модели в формате bundle: маленький случайный лес, обученный на pipeline_frame."""
    from housing_price.train import build_bundle, train_and_evaluate

    config = {**params, "train": {**params["train"], "model": "random_forest"}}
    model, metrics, _ = train_and_evaluate(pipeline_frame, config)
    versions = {"data_sha256": "0" * 64, "contract_version": "1.0.0"}
    path = tmp_path / "models" / "model.joblib"
    path.parent.mkdir(parents=True)
    joblib.dump(build_bundle(model, config, metrics, versions), path)
    return path


@pytest.fixture
def load_script():
    """Загрузка скрипта из scripts/ как модуля: тесты вызывают его функции без subprocess."""
    root = Path(__file__).resolve().parents[1]

    def load(name: str):
        path = root / "scripts" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(f"scripts_{name}", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module

    return load
