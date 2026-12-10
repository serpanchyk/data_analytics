import csv
import html
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

HERE = Path(__file__).resolve().parent
DB = HERE / "answers.db"
CSV_OUT = HERE.parent / "lr9_відповіді_13.csv"
TEMPLATE = HERE.parent / "source" / "ЛР9_для_студентів" / "анкети" / "варіант_13_шаблон.csv"
COLS = next(csv.reader(open(TEMPLATE, encoding="utf-8")))[1:]

BLOCK1 = [
    ("Ціна: чи це «доступна ціна» для фітнес-браслета?", "price", [1, 2, 3, 4, 6, 8], "тис. грн"),
    ("Автономність: чи це «довго працює»?", "battery", [3, 5, 7, 10, 14, 21], "днів"),
    ("Похибка пульсу: чи це «точний» браслет?", "err", [1, 2, 3, 5, 7, 10], "%"),
    ("Вага: чи це «легкий» браслет?", "weight", [20, 25, 30, 35, 45, 55], "г"),
]
IMPORTANCE = [("price", "ціна"), ("battery", "автономність"), ("err", "похибка пульсу"), ("weight", "вага")]
PRICES = ["1", "3,5", "8"]
DAYS = ["3", "8,5", "21"]


def db():
    con = sqlite3.connect(DB)
    con.execute("create table if not exists answers (id integer primary key autoincrement, "
                + ", ".join(f'"{c}" integer not null' for c in COLS) + ")")
    return con


def export():
    with db() as con:
        rows = con.execute("select " + ", ".join(f'"{c}"' for c in COLS) + " from answers order by id").fetchall()
    with open(CSV_OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["респондент"] + COLS)
        for k, r in enumerate(rows, 1):
            w.writerow([f"R{k:02d}"] + list(r))
    return len(rows)


def count():
    with db() as con:
        return con.execute("select count(*) from answers").fetchone()[0]


CSS = """
:root{color-scheme:light dark;--bg:light-dark(#fff,#111614);--ink:light-dark(#18201a,#e8eee6);--mut:light-dark(#5b665d,#9aa69c);--line:light-dark(#dfe5df,#2a332b);--card:light-dark(#f4f7f3,#18201a);--g:light-dark(#1d7a4a,#4fc184)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.5 system-ui,sans-serif}
main{max-width:680px;margin:auto;padding:24px 16px 60px}h1{font-size:30px;line-height:1.1;margin:0 0 8px}h2{font-size:20px;margin:28px 0 8px}
.mut{color:var(--mut);font-size:15px}fieldset{border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:12px 0;background:var(--card)}
legend{font-weight:600;padding:0 4px}.q{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:8px 0;border-top:1px solid var(--line)}
.q:first-of-type{border-top:0}.opts{display:flex;gap:6px;flex-wrap:wrap}.opts label{display:inline-flex;align-items:center;justify-content:center;min-width:44px;min-height:44px;border:1px solid var(--line);border-radius:8px;cursor:pointer;background:var(--bg);padding:0 8px}
.opts input{position:absolute;opacity:0}.opts input:checked+span{font-weight:700}.opts label:has(input:checked){background:var(--g);color:#fff;border-color:var(--g)}
.opts label:has(input:focus-visible){outline:3px solid var(--g)}.q.wide{flex-direction:column;align-items:stretch}
button{font:inherit;font-weight:700;min-height:52px;width:100%;border:0;border-radius:10px;background:var(--g);color:#fff;margin-top:16px;cursor:pointer}
"""


def radios(name, values, labels=None):
    labels = labels or [str(v) for v in values]
    return '<div class="opts">' + "".join(
        f'<label><input type="radio" name="{name}" value="{v}" required><span>{html.escape(l)}</span></label>'
        for v, l in zip(values, labels)) + "</div>"


def form_page():
    parts = [f"<!DOCTYPE html><html lang=uk><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
             f"<title>Анкета: фітнес-браслет</title><style>{CSS}</style></head><body><main>",
             "<h1>Анкета: який фітнес-браслет вам підходить</h1>",
             "<p class=mut>Анонімно, 4–5 хвилин. Правильних відповідей немає: цікавлять ваші вимоги до браслета, а не ви. Імен не збираємо. Відповіді — для лабораторної з аналізу даних.</p>",
             "<form method=post action=/>",
             "<h2>1. Так чи ні</h2>"]
    for title, key, levels, unit in BLOCK1:
        parts.append(f"<fieldset><legend>{html.escape(title)}</legend>")
        for v in levels:
            parts.append(f'<div class="q"><span>{v} {unit}</span>{radios(f"{key}={v}", [1, 0], ["так", "ні"])}</div>')
        parts.append("</fieldset>")
    parts.append("<h2>2. Наскільки важливий критерій</h2><p class=mut>1 — зовсім неважливий, 5 — дуже важливий.</p><fieldset>")
    for key, name in IMPORTANCE:
        parts.append(f'<div class="q wide"><span>{name}</span>{radios(f"важливість_{key}", [1, 2, 3, 4, 5])}</div>')
    parts.append("</fieldset><h2>3. Наскільки привабливий браслет</h2><p class=mut>0 — точно ні, 10 — ідеально.</p><fieldset>")
    for a, p in enumerate(PRICES):
        for b, d in enumerate(DAYS):
            parts.append(f'<div class="q wide"><span>ціна {p} тис. грн і автономність {d} днів</span>{radios(f"оцінка_{a}_{b}", list(range(11)))}</div>')
    parts.append("</fieldset><button>Надіслати</button></form></main></body></html>")
    return "".join(parts)


def msg_page(text):
    return (f"<!DOCTYPE html><html lang=uk><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Анкета</title><style>{CSS}</style></head><body><main><h1>{html.escape(text)}</h1></main></body></html>")


class H(BaseHTTPRequestHandler):
    def send(self, code, body):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/count":
            self.send(200, msg_page(f"Відповідей: {count()}"))
        else:
            self.send(200, form_page())

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        q = parse_qs(self.rfile.read(n).decode())
        try:
            vals = [int(q[c][0]) for c in COLS]
        except (KeyError, ValueError):
            self.send(400, msg_page("Будь ласка, дайте відповідь на всі питання."))
            return
        with db() as con:
            con.execute("insert into answers (" + ", ".join(f'"{c}"' for c in COLS) + ") values ("
                        + ", ".join("?" * len(COLS)) + ")", vals)
        total = export()
        print(f"нова відповідь, усього {total}", flush=True)
        self.send(200, msg_page("Дякую! Відповідь збережено."))

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    db().close()
    print(f"анкета: http://0.0.0.0:{port}/ | лічильник: /count | база: {DB}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
