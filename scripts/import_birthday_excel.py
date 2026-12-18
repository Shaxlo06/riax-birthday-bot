from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from riax_bot.config import Settings
from riax_bot.database import SupabaseRepository
from riax_bot.excel_import import (
    build_private_import_sql,
    import_private_workbook,
    validate_private_workbook,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="RIAX 2026–2027 Excel tarixini Supabase'ga import qilish")
    parser.add_argument("xlsx", type=Path, help="Shaxsiy Excel faylining lokal yo‘li")
    parser.add_argument("--apply", action="store_true", help="Tekshiruvdan keyin Supabase'ga yozish")
    parser.add_argument(
        "--sql-output",
        type=Path,
        help="Secret eksport qilinmasa, SQL Editor uchun vaqtinchalik SQL fayl yaratish",
    )
    args = parser.parse_args()
    summary = validate_private_workbook(args.xlsx)
    print(f"Tekshirildi: {summary['employees']} xodim, {summary['paid_cells']} to‘lov, {summary['exempt_cells']} *")
    if args.sql_output:
        args.sql_output.write_text(build_private_import_sql(args.xlsx), encoding="utf-8")
        print(f"SQL import tayyorlandi: {args.sql_output}")
        return
    if not args.apply:
        print("Dry-run yakunlandi. Import uchun --apply qo‘shing.")
        return
    settings = Settings.from_env()
    repo = SupabaseRepository(settings.supabase_url, settings.supabase_key)
    result = import_private_workbook(repo, args.xlsx, settings.admin_id)
    print(
        "Import yakunlandi: "
        f"{result['employees']} xodim, {result['payments_imported']} yangi/yangilangan to‘lov, "
        f"{result['payments_skipped']} tasdiqlangan to‘lov o‘tkazib yuborildi."
    )


if __name__ == "__main__":
    main()
