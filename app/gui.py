#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
票整 InvoiceTidy - 极简桌面端主程序（pywebview + invoice_kit）
支持 Windows 原生拖放文件/文件夹，与 CLI / AI Skill 共用同一核心引擎。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import invoice_kit as kit  # noqa: E402

# 支持用户在 ~/.invoicetidy/config.json 中声明额外依赖路径（追加到末尾避免覆盖系统二进制包）
for extra_site in kit.load_user_config().get("extra_site_paths", []):
    if isinstance(extra_site, str) and os.path.isdir(extra_site) and extra_site not in sys.path:
        sys.path.append(extra_site)

import webview  # noqa: E402
from webview.dom import DOMEventHandler  # noqa: E402


class InvoiceTidyApi:
    def __init__(self) -> None:
        self._window: webview.Window | None = None

    def bind_window(self, window: webview.Window) -> None:
        self._window = window

    def get_default_out_dir(self) -> str:
        return kit.get_default_out_parent()

    def save_default_out_dir(self, folder_path: str) -> None:
        if folder_path and os.path.isdir(folder_path):
            kit.save_user_config({"default_out_dir": folder_path})

    def _dir_has_direct_invoices(self, d: Path) -> bool:
        for p in d.iterdir():
            if p.is_file() and p.suffix.lower() in kit.IMAGE_EXTS and kit.STD_NAME_RE.match(p.stem):
                return True
        return False

    def _infer_global_batch_root(self, target_dir: Path) -> Path:
        """
        若用户直接选中了子发送目录（如 2026-11-采购验收\\第三次发票发送），
        自动向上检测其父目录是否属于同一采购大项目（含账本或直接包含标准编号发票）。
        """
        found_meta = kit.locate_batch_root(target_dir)
        if found_meta != target_dir:
            return found_meta
        parent = target_dir.parent
        if parent != target_dir and parent.is_dir():
            if self._dir_has_direct_invoices(parent):
                return parent
        return target_dir

    def list_batches(self, parent_dir: str) -> list[dict[str, Any]]:
        selected = Path(parent_dir).resolve()
        if not selected.is_dir():
            return []

        ignored = {"原始PDF", "核算资料", "outputs", "重复发票", "待人工核对"}
        result: list[dict[str, Any]] = []

        # 1. 检测用户选中的目录本身是不是一个直接可用的目标目录
        has_direct_inv = self._dir_has_direct_invoices(selected)
        sub_dirs = [d for d in selected.iterdir() if d.is_dir() and d.name not in ignored]
        sub_dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)

        if has_direct_inv or not sub_dirs:
            global_root = self._infer_global_batch_root(selected)
            sc = kit.scan_existing_batch(global_root)
            result.append({
                "name": selected.name,
                "path": str(selected),
                "batch_root": str(global_root),
                "max_seq": sc["global_max_seq"],
                "invoice_count": sc["invoice_count"],
                "total_amount": sc["total_amount"],
                "is_direct_target": True,
            })

        # 2. 列出其下的子目录项目（如果有）
        for d in sub_dirs[:12]:
            global_root = self._infer_global_batch_root(d)
            sc = kit.scan_existing_batch(global_root)
            result.append({
                "name": d.name,
                "path": str(d),
                "batch_root": str(global_root),
                "max_seq": sc["global_max_seq"],
                "invoice_count": sc["invoice_count"],
                "total_amount": sc["total_amount"],
                "is_direct_target": False,
            })
        return result

    def pick_files(self) -> list[str]:
        if not self._window:
            return []
        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=True,
            file_types=("发票文件 (*.pdf;*.png;*.jpg;*.jpeg)", "所有文件 (*.*)"),
        )
        return list(files) if files else []

    def pick_folder(self, title: str = "选择文件夹") -> str:
        if not self._window:
            return ""
        dirs = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return str(dirs[0]) if dirs else ""

    def open_folder(self, folder_path: str) -> bool:
        p = Path(folder_path)
        if p.exists():
            os.startfile(str(p))
            return True
        return False

    def reveal_file(self, file_path: str) -> bool:
        p = Path(file_path)
        if p.exists():
            subprocess.Popen(["explorer", f"/select,{str(p)}"])
            return True
        return False

    def process_paths(self, paths: list[str], opts: dict[str, Any]) -> dict[str, Any]:
        files = kit.collect_input_files(paths)
        if not files:
            return {"error": "未找到可处理的 PDF 或图片文件。"}

        mode = opts.get("mode", "new")
        dpi = int(opts.get("dpi", kit.DEFAULT_DPI))
        archive_pdf = bool(opts.get("archive_pdf", False))
        write_csv = bool(opts.get("write_csv", False))
        append_total = bool(opts.get("append_total_to_dir", True))

        try:
            if mode == "new":
                out_parent = Path(opts.get("out_parent") or kit.get_default_out_parent()).resolve()
                out_parent.mkdir(parents=True, exist_ok=True)
                raw_name = (opts.get("new_name") or "").strip() or kit.datetime.now().strftime("%Y-%m-%d_发票整理")
                batch_root = out_parent / raw_name
                if batch_root.exists() and any(batch_root.iterdir()):
                    batch_root = out_parent / f"{raw_name}_{kit.datetime.now().strftime('%H%M%S')}"
                batch_root.mkdir(parents=True, exist_ok=True)
                meta = {
                    "batch_name": raw_name,
                    "created_at": kit.datetime.now().strftime("%Y-%m-%d"),
                    "max_seq": 0,
                    "invoices": {},
                    "hashes": {},
                }
                res = kit.process_files_into_batch(
                    batch_root=batch_root,
                    out_dir=batch_root,
                    input_files=files,
                    meta=meta,
                    start_seq=1,
                    dpi=dpi,
                    archive_pdf=archive_pdf,
                    write_csv=write_csv,
                )
                if append_total and res["added_count"] > 0:
                    amt_tag = kit.fmt_dir_amount(kit.Decimal(res["added_total"]))
                    new_root = batch_root.with_name(f"{batch_root.name}-{amt_tag}")
                    if not new_root.exists():
                        batch_root.rename(new_root)
                        kit.migrate_meta_root(batch_root, new_root, meta)
                        res["batch_root"] = str(new_root)
                        res["out_dir"] = str(new_root)
                        for rec in res["added"]:
                            rec["outputs"] = [str(new_root / Path(o).name) for o in rec["outputs"]]
                return res

            # append 模式：沿整个项目全局最大号续编
            selected_target = Path(opts.get("batch_root") or opts.get("out_parent") or "").resolve()
            if not selected_target.is_dir():
                return {"error": f"目标目录不存在：{selected_target}"}

            global_root = self._infer_global_batch_root(selected_target)
            scan = kit.scan_existing_batch(global_root)
            meta = scan["meta"]
            start_seq = scan["global_max_seq"] + 1
            sub_mode = opts.get("sub_mode", "root")

            if sub_mode == "auto":
                sub_name = kit.guess_next_sub_dir_name(global_root)
                out_dir = global_root / sub_name
            elif sub_mode == "custom":
                custom = (opts.get("custom_sub_dir") or "").strip()
                out_dir = (selected_target / custom) if custom else selected_target
            else:
                # 直接放入用户选中的目录（例如直接放进 第三次发票发送）
                out_dir = selected_target

            res = kit.process_files_into_batch(
                batch_root=global_root,
                out_dir=out_dir,
                input_files=files,
                meta=meta,
                start_seq=start_seq,
                dpi=dpi,
                archive_pdf=archive_pdf,
                write_csv=write_csv,
            )
            res["previous_max_seq"] = scan["global_max_seq"]

            if sub_mode == "auto" and out_dir != global_root and res["added_count"] > 0:
                amt_tag = kit.fmt_dir_amount(kit.Decimal(res["added_total"]))
                new_sub = out_dir.with_name(f"{out_dir.name}-{amt_tag}")
                if not new_sub.exists():
                    out_dir.rename(new_sub)
                    res["out_dir"] = str(new_sub)
                    for rec in res["added"]:
                        rec["outputs"] = [str(new_sub / Path(o).name) for o in rec["outputs"]]
                    old_prefix = f"{out_dir.name}/"
                    new_prefix = f"{new_sub.name}/"
                    for rec in meta.get("invoices", {}).values():
                        if isinstance(rec, dict) and str(rec.get("file", "")).startswith(old_prefix):
                            rec["file"] = new_prefix + rec["file"][len(old_prefix):]
                    kit.save_meta(global_root, meta)

            return res
        except Exception as e:
            return {"error": str(e)}


def bind_native_drop(window: webview.Window) -> None:
    def on_drop(e: dict[str, Any]) -> None:
        files = e.get("dataTransfer", {}).get("files", [])
        paths = [f["pywebviewFullPath"] for f in files if isinstance(f, dict) and f.get("pywebviewFullPath")]
        if paths:
            payload = json.dumps(paths, ensure_ascii=False)
            window.evaluate_js(f"window.__onNativeDrop && window.__onNativeDrop({payload});")

    window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)


def main() -> None:
    api = InvoiceTidyApi()
    ui_path = Path(__file__).resolve().parent / "ui.html"
    window = webview.create_window(
        title="票整 InvoiceTidy",
        url=ui_path.as_uri(),
        js_api=api,
        width=820,
        height=640,
        min_size=(700, 520),
        background_color="#FFFFFF",
    )
    api.bind_window(window)
    webview.start(bind_native_drop, window, debug=False)


if __name__ == "__main__":
    main()
