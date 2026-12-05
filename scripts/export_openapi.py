"""Экспорт OpenAPI-схемы API (ЛР7) и проверка, что сохраненная схема совпадает с кодом.

    python scripts/export_openapi.py --output reports/openapi/lr7-openapi.json
    python scripts/export_openapi.py --check reports/openapi/lr7-openapi.json

Схема строится через create_app().openapi(): модель при этом не загружается.
--check завершается с кодом 1, если файла нет или он отличается от схемы текущего кода.
"""

import argparse
import difflib
import json
import sys
from pathlib import Path

from housing_price.api import create_app

DIFF_LINES = 30


def render_schema() -> str:
    """Схема кода в том виде, в каком она хранится в reports/openapi/."""
    schema = create_app().openapi()
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_schema(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # newline="\n": на Windows без него файл получит CRLF и --check сочтет схему измененной.
    with path.open("w", encoding="utf-8", newline="\n") as file:
        file.write(render_schema())


def schema_diff(path: Path) -> list[str]:
    """Отличия сохраненной схемы от схемы кода; пустой список — схемы совпадают."""
    saved = path.read_text(encoding="utf-8").splitlines(keepends=True)
    current = render_schema().splitlines(keepends=True)
    return list(difflib.unified_diff(saved, current, f"{path} (сохранена)", "схема кода"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="записать схему кода в файл")
    mode.add_argument("--check", type=Path, help="сравнить файл со схемой кода")
    args = parser.parse_args(argv)

    if args.output:
        write_schema(args.output)
        print(f"схема OpenAPI сохранена: {args.output}")
        return 0

    path = args.check
    update = f"обновите: python scripts/export_openapi.py --output {path}"
    if not path.is_file():
        print(f"файла схемы нет: {path}; {update}", file=sys.stderr)
        return 1
    diff = schema_diff(path)
    if diff:
        print(f"схема {path} не совпадает с кодом; {update}", file=sys.stderr)
        sys.stderr.writelines(diff[:DIFF_LINES])
        if len(diff) > DIFF_LINES:
            print(f"... еще {len(diff) - DIFF_LINES} строк отличий", file=sys.stderr)
        return 1
    print(f"схема OpenAPI совпадает с кодом: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
