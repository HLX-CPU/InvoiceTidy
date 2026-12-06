#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
票整 InvoiceTidy - 极简桌面端主程序（pywebview + invoice_kit）
支持：
1. 发票 PDF / 截图拖放整理（新批次从 1 开始 / 同批次跨目录沿全局最大号）
2. 发票与实物照片体积上限智能压缩（MB）
3. 实物照片纯离线可视化配对 + 可选 OpenAI 兼容视觉大模型 AI 一键配对
"""

from __future__ import annotations

import base64
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
import urllib.error
import urllib.request

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import invoice_kit as kit  # noqa: E402

# 支持用户在 ~/.invoicetidy/config.json 中声明额外依赖路径（追加到末尾避免覆盖系统二进制包）
for extra_site in kit.load_user_config().get("extra_site_paths", []):
    if isinstance(extra_site, str) and os.path.isdir(extra_site) and extra_site not in sys.path:
        sys.path.append(extra_site)

from PIL import Image, ImageOps  # noqa: E402
import webview  # noqa: E402
from webview.dom import DOMEventHandler  # noqa: E402


def _make_thumb_data_url(img_path: Path, max_side: int = 360, quality: int = 75) -> str:
    with Image.open(img_path) as raw_im:
        im = ImageOps.exif_transpose(raw_im)
        if im.mode != "RGB":
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = BytesIO()
        im.save(buf, format="JPEG", quality=quality, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"


class InvoiceTidyApi:
    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self._photo_temp_dirs: list[Path] = []
        import atexit
        atexit.register(lambda: kit.cleanup_temp_dirs(self._photo_temp_dirs))

    def bind_window(self, window: webview.Window) -> None:
        self._window = window

    # ---------------- 配置存取 ----------------

    def get_default_out_dir(self) -> str:
        return kit.get_default_out_parent()

    def save_default_out_dir(self, folder_path: str) -> None:
        if folder_path and os.path.isdir(folder_path):
            kit.save_user_config({"default_out_dir": folder_path})

    def get_settings(self) -> dict[str, Any]:
        cfg = kit.load_user_config()
        return {
            "default_out_dir": kit.get_default_out_parent(),
            "max_mb": float(cfg.get("max_mb", 0.0) or 0.0),
            "ai_base_url": str(cfg.get("ai_base_url", "")),
            "ai_api_key": str(cfg.get("ai_api_key", "")),
            "ai_model": str(cfg.get("ai_model", "")),
        }

    def save_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        allowed = {"default_out_dir", "max_mb", "ai_base_url", "ai_api_key", "ai_model"}
        clean = {k: v for k, v in (patch or {}).items() if k in allowed}
        kit.save_user_config(clean)
        return self.get_settings()

    # ---------------- 批次目录探测 ----------------

    def _dir_has_direct_invoices(self, d: Path) -> bool:
        for p in d.iterdir():
            if p.is_file() and p.suffix.lower() in kit.IMAGE_EXTS and kit.STD_NAME_RE.match(p.stem):
                return True
        return False

    def _infer_global_batch_root(self, target_dir: Path) -> Path:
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

    # ---------------- 文件与系统对话框 ----------------

    def pick_files(self) -> list[str]:
        if not self._window:
            return []
        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=True,
            file_types=(
                "发票与压缩包 (*.pdf;*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.zip;*.rar;*.7z;*.tar;*.tgz)",
                "所有文件 (*.*)",
            ),
        )
        return list(files) if files else []

    def pick_photos(self) -> list[str]:
        if not self._window:
            return []
        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=True,
            file_types=("实物照片与压缩包 (*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.zip;*.rar;*.7z)", "所有文件 (*.*)"),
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

    # ---------------- 发票整理与体积压缩 ----------------

    def compress_existing_folder(self, folder_path: str, max_mb: float) -> dict[str, Any]:
        p = Path(folder_path).resolve()
        if not p.is_dir():
            return {"error": f"目录不存在：{p}"}
        if not max_mb or float(max_mb) <= 0:
            return {"error": "请先设置大于 0 的体积上限（MB）。"}
        res = kit.compress_folder_images(p, max_mb=float(max_mb))
        res["folder"] = str(p)
        return res

    def process_paths(self, paths: list[str], opts: dict[str, Any]) -> dict[str, Any]:
        files, temp_dirs = kit.collect_input_files_with_cleanup(paths)
        if not files:
            kit.cleanup_temp_dirs(temp_dirs)
            return {"error": "未找到可处理的 PDF、图片或压缩包内发票文件。"}

        mode = opts.get("mode", "new")
        dpi = int(opts.get("dpi", kit.DEFAULT_DPI))
        max_mb = float(opts.get("max_mb", 0.0) or 0.0)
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
                    max_mb=max_mb,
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
                max_mb=max_mb,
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
        finally:
            kit.cleanup_temp_dirs(temp_dirs)

    # ---------------- 实物照片配对（离线可视化 + AI 一键自动配对） ----------------

    def scan_pairing_folder(self, folder_path: str) -> dict[str, Any]:
        folder = Path(folder_path).resolve()
        if not folder.is_dir():
            return {"error": f"目录不存在：{folder}", "invoices": []}

        global_root = self._infer_global_batch_root(folder)
        scan = kit.scan_existing_batch(global_root)
        meta_by_seq: dict[int, dict[str, Any]] = {}
        for rec in scan["meta"].get("invoices", {}).values():
            if isinstance(rec, dict) and "seq" in rec:
                meta_by_seq[int(rec["seq"])] = rec

        # 找出所有已有实物照的序号集合（支持一票多图：-实物.jpg / -实物-2.jpg）
        paired_seqs: dict[int, list[Path]] = {}
        invoice_files: list[tuple[int, str, Path]] = []
        for p in sorted(folder.iterdir(), key=lambda x: x.name):
            if not p.is_file() or p.suffix.lower() not in kit.IMAGE_EXTS:
                continue
            m = kit.STD_NAME_RE.match(p.stem)
            if not m:
                continue
            seq = int(m.group("seq"))
            amt = m.group("amount")
            tag = m.group("tag") or ""
            if tag.startswith("实物"):
                paired_seqs.setdefault(seq, []).append(p)
            elif tag in ("", "发票", "01"):
                invoice_files.append((seq, amt, p))

        invoice_files.sort(key=lambda x: x[0])
        items = []
        for seq, amt, inv_path in invoice_files:
            mrec = meta_by_seq.get(seq, {})
            item_desc = str(mrec.get("item") or "").strip()
            seller = str(mrec.get("seller") or "").strip()
            existing_photos = paired_seqs.get(seq, [])
            if not item_desc and not existing_photos:
                try:
                    parsed = kit.try_ocr_image_invoice(inv_path)
                    item_desc = parsed.item_summary or ""
                    seller = seller or parsed.seller or ""
                except Exception:
                    pass
            paired_thumbs = [
                {"name": pp.name, "thumb": _make_thumb_data_url(pp, max_side=200, quality=70)}
                for pp in existing_photos
            ]
            items.append({
                "seq": seq,
                "amount": amt,
                "invoice_name": inv_path.name,
                "invoice_path": str(inv_path),
                "size_mb": round(inv_path.stat().st_size / (1024 * 1024), 2),
                "item": item_desc or seller or "点击查看发票",
                "seller": seller,
                "paired": len(existing_photos) > 0,
                "paired_count": len(existing_photos),
                "paired_photos": paired_thumbs,
            })

        return {"folder": str(folder), "invoices": items}

    def load_photo_thumbnails(self, paths: list[str]) -> list[dict[str, Any]]:
        collected, temp_dirs = kit.collect_input_files_with_cleanup(paths, allowed_exts=kit.IMAGE_EXTS)
        self._photo_temp_dirs.extend(temp_dirs)
        out = []
        for p in collected:
            try:
                thumb = _make_thumb_data_url(p, max_side=320, quality=72)
                out.append({
                    "path": str(p),
                    "name": p.name,
                    "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
                    "thumb": thumb,
                })
            except Exception:
                continue
        return out

    def apply_pairings(self, pairs: list[dict[str, str]], max_mb: float = 0.0, move_source: bool = False) -> dict[str, Any]:
        done = []
        errors = []
        for pair in pairs or []:
            inv_p = pair.get("invoice_path", "")
            pho_p = pair.get("photo_path", "")
            if not inv_p or not pho_p:
                continue
            try:
                target = kit.pair_physical_photo(
                    invoice_path=Path(inv_p),
                    photo_path=Path(pho_p),
                    max_mb=float(max_mb or 0.0),
                    move_source=bool(move_source),
                )
                done.append({
                    "target": str(target),
                    "name": target.name,
                    "size_mb": round(target.stat().st_size / (1024 * 1024), 2),
                })
            except Exception as e:
                errors.append(f"{Path(pho_p).name}: {e}")
        return {"applied": len(done), "done": done, "errors": errors}

    @staticmethod
    def _chat_endpoints(base_url: str) -> list[str]:
        base = (base_url or "").strip().rstrip("/")
        if not base:
            return []
        if base.endswith("/chat/completions"):
            return [base]
        # 若用户只填了根域名（如 https://api.example.com），优先尝试 /v1/chat/completions，避免命中前端 HTML
        from urllib.parse import urlparse
        path = (urlparse(base).path or "").rstrip("/")
        if not path:
            return [f"{base}/v1/chat/completions", f"{base}/chat/completions"]
        return [f"{base}/chat/completions", f"{base}/v1/chat/completions"]

    def _post_chat_completions(
        self,
        base_url: str,
        api_key: str,
        payload_dict: dict[str, Any],
        timeout: int = 30,
    ) -> tuple[dict[str, Any] | None, str]:
        endpoints = self._chat_endpoints(base_url)
        if not endpoints:
            return None, "请先填写 API Base URL。"

        payload = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "InvoiceTidy/1.0",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        last_err = ""
        for ep in endpoints:
            req = urllib.request.Request(ep, data=payload, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    body_text = resp.read().decode("utf-8", errors="replace")
                stripped = body_text.lstrip()
                if stripped.startswith("<"):
                    last_err = f"{ep} 返回了网页 HTML 而非 JSON 接口响应"
                    continue
                raw = json.loads(body_text)
                if isinstance(raw, dict) and "choices" in raw:
                    return raw, ""
                if isinstance(raw, dict) and "error" in raw:
                    err_obj = raw["error"]
                    msg = err_obj.get("message", str(err_obj)) if isinstance(err_obj, dict) else str(err_obj)
                    last_err = f"接口返回错误：{msg[:240]}"
                    continue
                last_err = f"{ep} 返回缺少 choices 字段：{body_text[:180]}"
            except urllib.error.HTTPError as he:
                detail = he.read().decode("utf-8", errors="replace")[:240]
                last_err = f"HTTP {he.code}: {detail}"
                if he.code in (401, 403):
                    break
            except Exception as e:
                last_err = str(e)
        return None, last_err or "接口请求失败"

    def fetch_ai_models(self, base_url: str, api_key: str) -> dict[str, Any]:
        """测试接口连通性并拉取可用模型列表，自动将视觉/多模态模型排在前面。"""
        base = (base_url or "").strip().rstrip("/")
        key = (api_key or "").strip()
        if not base:
            return {"error": "请先填写 API Base URL。"}

        # 去掉末尾可能多填的 /chat/completions
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]

        headers = {"Accept": "application/json", "User-Agent": "InvoiceTidy/1.0"}
        if key:
            headers["Authorization"] = f"Bearer {key}"

        urls_to_try = []
        if not base.endswith("/v1"):
            urls_to_try.append(f"{base}/v1/models")
        urls_to_try.append(f"{base}/models")
        # 兼容本地 Ollama
        if "11434" in base:
            root_ollama = base[:-3] if base.endswith("/v1") else base
            urls_to_try.append(f"{root_ollama}/api/tags")

        last_err = ""
        raw_models: list[str] = []
        for url in urls_to_try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    text = resp.read().decode("utf-8", errors="replace")
                if text.lstrip().startswith("<"):
                    last_err = f"{url} 返回了网页 HTML"
                    continue
                data = json.loads(text)
                if isinstance(data, dict) and isinstance(data.get("data"), list):
                    raw_models = [str(m.get("id")) for m in data["data"] if isinstance(m, dict) and m.get("id")]
                elif isinstance(data, dict) and isinstance(data.get("models"), list):
                    raw_models = [
                        str(m.get("name") or m.get("id"))
                        for m in data["models"]
                        if isinstance(m, dict) and (m.get("name") or m.get("id"))
                    ]
                if raw_models:
                    break
            except urllib.error.HTTPError as he:
                body = he.read().decode("utf-8", errors="replace")[:180]
                last_err = f"HTTP {he.code}: {body}"
            except Exception as e:
                last_err = str(e)

        if not raw_models:
            return {"error": f"拉取模型列表失败：{last_err or '接口未返回模型数据'}"}

        vision_kw = (
            "vl", "vision", "4o", "gpt-4.1", "gpt-4.5", "gpt-5", "gpt-6",
            "o3", "o4", "gemini", "claude-3", "claude-4", "sonnet", "opus",
            "glm-4v", "glm-4.5v", "glm-4.6v", "qvq", "omni", "doubao",
            "llava", "pixtral", "minicpm-v", "internvl", "qwen2.5-vl", "qwen3-vl",
        )
        seen = set()
        vision_list = []
        other_list = []
        for mid in sorted(raw_models):
            if mid in seen:
                continue
            seen.add(mid)
            low = mid.lower()
            if any(k in low for k in vision_kw):
                vision_list.append({"id": mid, "is_vision": True})
            else:
                other_list.append({"id": mid, "is_vision": False})

        return {
            "ok": True,
            "count": len(vision_list) + len(other_list),
            "vision_count": len(vision_list),
            "models": vision_list + other_list,
        }

    def test_ai_vision_model(self, base_url: str, api_key: str, model: str) -> dict[str, Any]:
        """发送一张极小 16x16 纯红测试图，真实验证所选模型是否支持视觉识别并返回耗时。"""
        import time

        base = (base_url or "").strip().rstrip("/")
        key = (api_key or "").strip()
        mod = (model or "").strip()
        if not base or not mod:
            return {"error": "请先填写 Base URL 并选择一个模型。"}

        # 生成 16x16 红色 PNG 测试图
        im = Image.new("RGB", (16, 16), color=(220, 40, 40))
        buf = BytesIO()
        im.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        data_url = f"data:image/png;base64,{b64}"

        payload_dict = {
            "model": mod,
            "max_tokens": 256,
            "temperature": 0,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": "这张图片是什么颜色？只回复一个词。"},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }],
        }

        t0 = time.perf_counter()
        raw, err = self._post_chat_completions(base, key, payload_dict, timeout=35)
        if err or not raw:
            return {"error": f"视觉测试失败：{err}"}
        ms = int((time.perf_counter() - t0) * 1000)
        try:
            reply = raw["choices"][0]["message"]["content"]
            if isinstance(reply, list):
                reply = "".join(p.get("text", "") for p in reply if isinstance(p, dict))
            reply_str = str(reply or "").strip()[:60]
            return {"ok": True, "latency_ms": ms, "reply": reply_str or "(空回复)"}
        except Exception as e:
            return {"error": f"视觉测试返回解析异常：{e}"}

    def ai_auto_pair(self, invoices: list[dict[str, Any]], photos: list[dict[str, Any]]) -> dict[str, Any]:
        """调用任意 OpenAI 兼容视觉接口（Qwen-VL / Gemini / GPT / Ollama）进行实物与发票自动匹配。"""
        cfg = kit.load_user_config()
        base_url = str(cfg.get("ai_base_url", "")).strip().rstrip("/")
        api_key = str(cfg.get("ai_api_key", "")).strip()
        model = str(cfg.get("ai_model", "")).strip()
        if not base_url or not model:
            return {"error": "请先点击右上角「AI 设置」填写视觉模型 Base URL 与模型名称（如 Qwen-VL / Gemini / GPT / Ollama）。"}
        if not invoices or not photos:
            return {"error": "请确保左侧有待配对发票，且右侧已拖入实物照片。"}

        inv_lines = [
            f"- 发票ID={inv['seq']} | 文件={inv['invoice_name']} | 金额=¥{inv['amount']} | 物品={inv.get('item', '')} | 商家={inv.get('seller', '')}"
            for inv in invoices
        ]
        prompt = (
            "你是科研物资报销助手。请根据下面列出的待配对发票物品信息，与我随后发给你的多张带编号的实物照片进行一一匹配。\n"
            "待配对发票列表：\n" + "\n".join(inv_lines) + "\n\n"
            "请严格只返回一个 JSON 数组（不要加任何多余解释或 Markdown 代码块以外的文字），格式如下：\n"
            '[{"seq": 30, "photo_index": 0, "reason": "简短中文匹配依据（12字以内）"}]\n'
            "规则：同一张发票允许匹配多张实物照片（如一张发票包含多种物品，分别拍了多张照片）；每张实物照片最多归属一张发票；无法确定的宁可不匹配也不要乱配。"
        )

        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        # 若有发票未能 OCR 提取出物品名，附带该发票的清晰缩略图让视觉模型直接看懂发票内容
        for inv in invoices:
            item_txt = str(inv.get("item") or "").strip()
            inv_path = Path(str(inv.get("invoice_path") or ""))
            if (not item_txt or item_txt == "点击查看发票") and inv_path.is_file():
                inv_thumb = _make_thumb_data_url(inv_path, max_side=720, quality=75)
                content.append({"type": "text", "text": f"补充发票原图（发票ID={inv['seq']}，金额=¥{inv['amount']}）："})
                content.append({"type": "image_url", "image_url": {"url": inv_thumb}})

        for idx, pho in enumerate(photos):
            p = Path(pho["path"])
            if not p.is_file():
                continue
            thumb_url = _make_thumb_data_url(p, max_side=512, quality=70)
            content.append({"type": "text", "text": f"实物照片 photo_index={idx}（原文件名：{p.name}）："})
            content.append({"type": "image_url", "image_url": {"url": thumb_url}})

        payload_dict = {
            "model": model,
            "temperature": 0.1,
            "messages": [{"role": "user", "content": content}],
        }

        raw, err = self._post_chat_completions(base_url, api_key, payload_dict, timeout=120)
        if err or not raw:
            return {"error": f"AI 接口调用失败：{err}"}

        try:
            text = raw["choices"][0]["message"]["content"]
            if isinstance(text, list):
                text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
            m = re.search(r"\[[\s\S]*\]", text or "")
            if not m:
                return {"error": f"AI 返回格式无法解析为 JSON 数组：{(text or '')[:200]}"}
            matches = json.loads(m.group(0))
            return {"matches": matches}
        except Exception as e:
            return {"error": f"解析 AI 匹配结果失败: {e}"}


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
        width=880,
        height=680,
        min_size=(760, 560),
        background_color="#FFFFFF",
    )
    api.bind_window(window)
    webview.start(bind_native_drop, window, debug=False)


if __name__ == "__main__":
    main()
