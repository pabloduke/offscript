from pathlib import Path

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from psycopg.rows import dict_row

ROOT = Path(__file__).parent
app = FastAPI()
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    with psycopg.connect(row_factory=dict_row) as db:
        cuts = db.execute("SELECT id, title FROM cuts ORDER BY id").fetchall()

    return templates.TemplateResponse(
        request=request, name="index.html", context={"cuts": cuts}
    )
