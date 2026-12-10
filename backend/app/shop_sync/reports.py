from __future__ import annotations

import csv
import hashlib
import io
import re
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from sqlmodel import Session, select

from app.db.models import utc_now
from app.shop_sync.models import ReportKind, ShopPlatform, ShopRecord, ShopReport, ShopRun
from app.shop_sync.storage import archive_file, copy_archive, storage_write

MAX_REPORT_BYTES = 25 * 1024 * 1024
SPREADSHEET_EXTENSIONS = {".csv", ".xlsx", ".xls"}
RECORD_FIELDS = {
    ReportKind.ORDERS: {
        "id": ("子订单编号", "子订单号", "子订单ID", "oid"),
        "parent_id": ("主订单编号", "主订单号", "订单编号", "tid"),
        "status": ("订单状态", "交易状态", "status"),
        "amount": ("实付金额", "买家实付金额", "payment"),
        "created_at": ("订单创建时间", "创建时间", "create_time"),
        "paid_at": ("付款时间", "订单付款时间", "支付时间", "pay_time"),
        "sku": ("商家编码", "SKU编码", "sku"),
        "quantity": ("购买数量", "商品数量", "数量", "num"),
    },
    ReportKind.REFUNDS: {
        "id": ("退款编号", "退款单编号", "退款单号", "售后编号", "refund_id"),
        "order_id": ("子订单编号", "子订单号", "子订单ID", "oid", "订单编号"),
        "parent_id": ("主订单编号", "主订单号", "tid"),
        "status": ("退款状态", "售后状态", "status"),
        "amount": ("实际退款金额", "退款金额", "退款金额(元)", "退款总额", "refund_fee"),
        "refunded_at": ("退款成功时间", "退款完成时间", "退款结束时间", "退款完结时间", "end_time"),
    },
}


class ReportError(ValueError):
    pass


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _csv_rows(payload: bytes):
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            content = payload.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ReportError("CSV 编码无法识别")
    first_line = content.partition("\n")[0]
    return csv.reader(io.StringIO(content), delimiter="\t" if "\t" in first_line else ",")


def _sheet_rows(payload: bytes, extension: str):
    if extension == ".csv":
        yield from _csv_rows(payload)
    elif extension == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ModuleNotFoundError as exc:
            raise ReportError("采集机缺少 XLSX 解析依赖，安装后可补跑") from exc

        with closing(
            load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
        ) as workbook:
            yield from workbook[workbook.sheetnames[0]].iter_rows(values_only=True)
    elif extension == ".xls":
        try:
            import xlrd
        except ModuleNotFoundError as exc:
            raise ReportError("采集机缺少 XLS 解析依赖，安装后可补跑") from exc

        with xlrd.open_workbook(file_contents=payload, on_demand=True) as workbook:
            sheet = workbook.sheet_by_index(0)
            for index in range(sheet.nrows):
                yield sheet.row_values(index)
    else:
        raise ReportError("报表文件必须为 CSV、XLSX、XLS 或 ZIP")


def _unpack_report(payload: bytes) -> tuple[bytes, str]:
    try:
        with ZipFile(io.BytesIO(payload)) as archive:
            sheets = [
                member
                for member in archive.infolist()
                if not member.is_dir()
                and Path(member.filename).suffix.lower() in SPREADSHEET_EXTENSIONS
            ]
            if len(sheets) != 1:
                raise ReportError("压缩包须只包含一份订单或退款报表")
            sheet = sheets[0]
            if sheet.file_size > MAX_REPORT_BYTES:
                raise ReportError("解压后报表超过 25 MB，请缩小同步日期范围")
            with archive.open(sheet) as source:
                content = source.read(MAX_REPORT_BYTES + 1)
            if len(content) > MAX_REPORT_BYTES:
                raise ReportError("解压后报表超过 25 MB，请缩小同步日期范围")
            return content, Path(sheet.filename).suffix.lower()
    except (BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ReportError("报表压缩包无法读取") from exc


def parse_report(
    path: Path, kind: ReportKind, columns: dict[str, str]
) -> dict[str, dict[str, str]]:
    if path.stat().st_size > MAX_REPORT_BYTES:
        raise ReportError("报表超过 25 MB，请缩小同步日期范围")
    with path.open("rb") as source:
        payload = source.read(MAX_REPORT_BYTES + 1)
    if len(payload) > MAX_REPORT_BYTES:
        raise ReportError("报表超过 25 MB，请缩小同步日期范围")
    extension = path.suffix.lower()
    if extension == ".zip":
        payload, extension = _unpack_report(payload)
    rows = _sheet_rows(payload, extension)
    records: dict[str, dict[str, str]] = {}
    fields = RECORD_FIELDS[kind]
    with closing(rows):
        header = [_text(value) for value in next(rows, [])]
        positions = {}
        for field, aliases in fields.items():
            names = (columns[field],) if field in columns else aliases
            for name in names:
                if name in header:
                    if header.count(name) != 1:
                        raise ReportError(f"报表列重复：{name}")
                    positions[field] = header.index(name)
                    break
        required = {"id", "status", "amount"} | (
            {"order_id"} if kind == ReportKind.REFUNDS else set()
        )
        if missing := required - positions.keys():
            raise ReportError(f"报表缺少必填列：{', '.join(sorted(missing))}")
        for row_number, row in enumerate(rows, start=2):
            if not any(_text(value) for value in row):
                continue
            if max(positions.values()) >= len(row):
                raise ReportError(f"第 {row_number} 行列数不完整")
            record = {field: _text(row[index]) for field, index in positions.items()}
            # CSV exports may preserve long identifiers as ="123" or with a leading apostrophe.
            for field in ("id", "order_id", "parent_id"):
                if field not in positions:
                    continue
                value = row[positions[field]]
                key = record[field]
                if isinstance(value, (float, int)) and len(key) > 15:
                    raise ReportError(f"第 {row_number} 行单号可能丢失精度，请使用文本格式或 CSV")
                record[field] = re.sub(r'^="([0-9]+)"$', r"\1", key).removeprefix("'")
                if re.fullmatch(r"\d+(?:\.\d+)?[eE][+-]?\d+", record[field]):
                    raise ReportError(f"第 {row_number} 行单号使用了科学计数法，请保留完整文本")
            identity = record["id"]
            if not identity:
                raise ReportError(f"第 {row_number} 行缺少订单或退款编号")
            if kind == ReportKind.REFUNDS and not record["order_id"]:
                raise ReportError(f"第 {row_number} 行退款缺少关联子订单号")
            if identity in records and records[identity] != record:
                raise ReportError(f"第 {row_number} 行单号重复且内容不同，请检查报表粒度")
            records[identity] = record
    return records


def artifact_path(root: Path, run_id: str, report: ShopReport) -> Path:
    return archive_file(root, run_id, f"{report.kind}-{report.sha256}{report.extension}")


def _check_original_report(path: Path, platform_name: str) -> None:
    if not 0 < path.stat().st_size <= MAX_REPORT_BYTES:
        raise ReportError(f"{platform_name}报表为空或超过 25 MB，请检查下载结果或缩短日期范围")
    extension = path.suffix.lower()
    try:
        if extension in {".zip", ".xlsx"}:
            with ZipFile(path) as archive:
                if extension == ".xlsx" and "xl/workbook.xml" in archive.namelist():
                    return
                if extension == ".zip" and any(
                    not entry.is_dir() and Path(entry.filename).suffix.lower() in SPREADSHEET_EXTENSIONS
                    for entry in archive.infolist()
                ):
                    return
        elif extension == ".xls":
            with path.open("rb") as source:
                if source.read(8) == bytes.fromhex("D0CF11E0A1B11AE1"):
                    return
        elif extension == ".csv":
            header = next(_csv_rows(path.read_bytes()), [])
            if len(header) > 1 and any(value.strip() for value in header):
                return
    except (BadZipFile, csv.Error, UnicodeError) as exc:
        raise ReportError(f"无法识别{platform_name}报表，请重新下载") from exc
    raise ReportError(f"请下载{platform_name}生成的 CSV、Excel 或包含报表的 ZIP 文件")


@storage_write
def import_report(
    db: Session,
    root: Path,
    run: ShopRun,
    kind: ReportKind,
    staged: Path,
    columns: dict[str, str],
) -> None:
    platform_name = {
        ShopPlatform.DOUYIN: "抖店",
        ShopPlatform.JD: "京东",
        ShopPlatform.PINDUODUO: "拼多多",
    }.get(run.platform)
    if platform_name:
        # Merchant exports can be encrypted. Keep the original file and let
        # the merchant open it using the password sent by the platform.
        _check_original_report(staged, platform_name)
        records = {}
    elif kind == ReportKind.QUICK_ACCOUNTANT_ORDERS:
        try:
            if staged.suffix.lower() != ".xlsx":
                raise ReportError("快计师返回的文件不是 Excel 订单报表")
            with ZipFile(staged) as workbook:
                if "xl/workbook.xml" not in workbook.namelist():
                    raise ReportError("快计师返回的文件不是 Excel 订单报表")
        except BadZipFile as exc:
            raise ReportError("快计师订单报表文件不完整") from exc
        records = {}
    else:
        records = parse_report(staged, kind, columns) if kind in RECORD_FIELDS else {}
    with staged.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    report = ShopReport(
        run_id=run.id,
        kind=kind,
        sha256=digest,
        extension=staged.suffix.lower(),
        row_count=len(records),
    )
    path = archive_file(root, run.id, f"{kind}-{digest}{report.extension}", existing=False)
    copy_archive(staged, path)
    # Limit the query batch to stay under SQLite's bind parameter limits.
    ids = list(records)
    for offset in range(0, len(ids), 500):
        batch = ids[offset : offset + 500]
        existing = db.exec(
            select(ShopRecord).where(
                ShopRecord.tenant_id == run.tenant_id,
                ShopRecord.connection_id == run.connection_id,
                ShopRecord.kind == kind,
                ShopRecord.platform_id.in_(batch),
            )
        ).all()
        by_id = {record.platform_id: record for record in existing}
        for identity in batch:
            record = by_id.get(identity)
            if record:
                record.data = records[identity]
                record.updated_at = utc_now()
            else:
                record = ShopRecord(
                    tenant_id=run.tenant_id,
                    connection_id=run.connection_id,
                    kind=kind,
                    platform_id=identity,
                    data=records[identity],
                )
            db.add(record)
    db.add(report)
    db.commit()
