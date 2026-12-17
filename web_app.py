"""Mobile-friendly web interface for MedReport. Run with: python web_app.py"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from core.analysis import enrich
from core.config import load_config
from core.logging_setup import setup_logging
from core.parser import MedicalParser
from core.pdf_report import export_pdf
from core.report import ReportBuilder
from core.vision import VisionAnalyzer, check_ollama

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
MAX_FILE_BYTES = 20 * 1024 * 1024

config = load_config()
setup_logging(config)
config.ensure_dirs()
logger = logging.getLogger("medreport.web")
app = FastAPI(title="MedReport", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")
templates = Jinja2Templates(directory=WEB / "templates")

_tasks: dict[str, dict[str, Any]] = {}
_tasks_lock = threading.Lock()


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(request, "index.html", {"request": request})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(WEB / "static" / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/app.apk")
def download_apk():
    """Скачивание APK-приложения (удобно при установке по QR-коду)."""
    apk = ROOT / "MedReport.apk"
    if not apk.exists():
        raise HTTPException(404, "MedReport.apk не найден — соберите его командой build_apk.bat")
    return FileResponse(
        apk,
        media_type="application/vnd.android.package-archive",
        filename="MedReport.apk",
    )


@app.get("/api/models")
def models():
    try:
        _, names, message = check_ollama(config)
        return {"models": names, "current": config.model, "message": message}
    except Exception as exc:
        return JSONResponse({"models": [], "current": config.model, "message": f"Ollama недоступна: {exc}"}, status_code=200)


def _run_analysis(task_id: str, paths: list[str], temp_dir: str) -> None:
    try:
        def progress(percent: int, message: str) -> None:
            with _tasks_lock:
                if task_id in _tasks:
                    _tasks[task_id]["progress"] = int(percent)
                    _tasks[task_id]["message"] = message

        analyzer = VisionAnalyzer(config=config, logger=logger)
        raw = analyzer.analyze_documents(paths, progress_cb=progress)
        report = MedicalParser().parse(raw)
        report = enrich(report)
        report = ReportBuilder().build(report)
        with _tasks_lock:
            _tasks[task_id].update({
                "status": "done", "progress": 100, "message": "Анализ завершён",
                "report": report, "data": report.to_dict(), "report_text": report.report_text,
            })
    except Exception as exc:
        logger.exception("Web analysis failed")
        with _tasks_lock:
            if task_id in _tasks:
                _tasks[task_id].update({"status": "error", "message": str(exc), "progress": 0})
    finally:
        # Uploaded photos are temporary and removed after processing.
        try:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass


@app.post("/api/analyze")
def analyze(files: list[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы один документ.")
    if len(files) > 20:
        raise HTTPException(status_code=400, detail="За один раз можно загрузить не более 20 изображений.")

    task_id = uuid.uuid4().hex
    temp_dir = tempfile.mkdtemp(prefix="medreport-")
    paths: list[str] = []
    total = 0
    try:
        for index, upload in enumerate(files, start=1):
            name = Path(upload.filename or f"document-{index}.png").name
            suffix = Path(name).suffix.lower()
            if suffix not in ALLOWED_EXTENSIONS:
                raise HTTPException(status_code=400, detail=f"Неподдерживаемый формат: {name}")
            content = upload.file.read(MAX_FILE_BYTES + 1)
            if not content:
                raise HTTPException(status_code=400, detail=f"Файл пустой: {name}")
            if len(content) > MAX_FILE_BYTES:
                raise HTTPException(status_code=413, detail=f"Файл {name} превышает лимит 20 МБ.")
            total += len(content)
            if total > 60 * 1024 * 1024:
                raise HTTPException(status_code=413, detail="Общий размер файлов превышает 60 МБ.")
            destination = Path(temp_dir) / f"{index:02d}_{name}"
            destination.write_bytes(content)
            paths.append(str(destination))
    except Exception:
        import shutil
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    finally:
        for upload in files:
            try:
                upload.file.close()
            except Exception:
                pass

    with _tasks_lock:
        _tasks[task_id] = {"status": "running", "progress": 0, "message": "Подготовка документов…"}
    threading.Thread(target=_run_analysis, args=(task_id, paths, temp_dir), daemon=True).start()
    return {"task_id": task_id}


@app.get("/api/tasks/{task_id}")
def task_status(task_id: str):
    with _tasks_lock:
        task = _tasks.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Задача не найдена или сервер был перезапущен.")
        return {k: v for k, v in task.items() if k not in {"report", "data", "report_text"}}


@app.get("/api/tasks/{task_id}/result")
def task_result(task_id: str):
    with _tasks_lock:
        task = _tasks.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Задача не найдена.")
        if task["status"] == "running":
            raise HTTPException(status_code=409, detail="Анализ ещё выполняется.")
        if task["status"] == "error":
            raise HTTPException(status_code=500, detail=task.get("message", "Ошибка анализа"))
        return {"data": task["data"], "report_text": task["report_text"]}


@app.get("/api/tasks/{task_id}/export.txt")
def export_txt(task_id: str):
    with _tasks_lock:
        task = _tasks.get(task_id)
        if not task or task.get("status") != "done":
            raise HTTPException(status_code=404, detail="Готовый отчёт не найден.")
        content = task["report_text"]
    path = config.reports_dir / f"medical_report_{task_id[:8]}.txt"
    path.write_text(content, encoding="utf-8")
    return FileResponse(path, filename="MedReport_отчёт.txt", media_type="text/plain; charset=utf-8")


@app.get("/api/tasks/{task_id}/export.pdf")
def export_pdf_file(task_id: str):
    with _tasks_lock:
        task = _tasks.get(task_id)
        if not task or task.get("status") != "done":
            raise HTTPException(status_code=404, detail="Готовый отчёт не найден.")
        report = task["report"]
    path = config.reports_dir / f"medical_report_{task_id[:8]}.pdf"
    try:
        export_pdf(report, str(path))
    except Exception as exc:
        logger.exception("PDF export failed")
        raise HTTPException(status_code=500, detail=f"Не удалось создать PDF: {exc}")
    return FileResponse(path, filename="MedReport_отчёт.pdf", media_type="application/pdf")


if __name__ == "__main__":
    host = os.getenv("MEDREPORT_WEB_HOST", "127.0.0.1")
    port = int(os.getenv("MEDREPORT_WEB_PORT", "8000"))
    print("MedReport Web запускается")
    print(f"На этом компьютере: http://127.0.0.1:{port}")
    if host == "0.0.0.0":
        print("Для Android откройте http://IP-АДРЕС-КОМПЬЮТЕРА:%s в той же Wi-Fi сети." % port)
        print("Не открывайте порт в интернет: у веб-версии пока нет авторизации.")
    uvicorn.run(app, host=host, port=port, log_level="info")
