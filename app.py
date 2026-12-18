import re
import sqlite3
from contextlib import closing
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


ORDNER = Path(__file__).resolve().parent
DATENBANK = (ORDNER / "titel.db").as_uri() + "?mode=rw"


def watchlist_anlegen():
    # Die Titel-ID unterscheidet auch gleichnamige Filme und Serien.
    with closing(sqlite3.connect(DATENBANK, uri=True)) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS watchlist (
                titel_id INTEGER PRIMARY KEY REFERENCES titel(id) ON DELETE CASCADE
            )
        """)
        # Bestehende Watchlists behalten ihre Einträge, zunächst als ungesehen.
        spalten = {zeile[1] for zeile in db.execute("PRAGMA table_info(watchlist)")}
        if "gesehen" not in spalten:
            db.execute("""
                ALTER TABLE watchlist ADD COLUMN gesehen INTEGER NOT NULL
                DEFAULT 0 CHECK (gesehen IN (0, 1))
            """)
        # NULL bedeutet unbewertet, 0 ist eine bewusst abgegebene Bewertung.
        if "sterne" not in spalten:
            db.execute("""
                ALTER TABLE watchlist ADD COLUMN sterne INTEGER
                CHECK (sterne IN (0, 1, 2, 3, 4, 5))
            """)
        db.commit()


def sterne_auswahl(titel_id, sterne):
    # Gleicher Name pro Titel: Die sechs Optionen bilden eine Radiogruppe.
    optionen = []
    for zahl in range(6):
        text = "1 Stern" if zahl == 1 else f"{zahl} Sterne"
        optionen.append(f"""
            <input type="radio" name="sterne-{titel_id}" value="{zahl}"
                   aria-label="{text}" title="{text}" autocomplete="off"
                   {'checked' if zahl == sterne else ''}>""")
    return "".join(optionen)


def titelliste():
    # LEFT JOIN behält auch Titel ohne Genre. Jede ID bekommt genau eine Zeile.
    with closing(sqlite3.connect(DATENBANK, uri=True)) as db:
        titel = db.execute("""
            SELECT t.id, t.name, t.art, t.jahr, group_concat(g.name, ', '),
                   t.laufzeit, t.bewertung, w.titel_id IS NOT NULL, w.gesehen, w.sterne
            FROM titel AS t
            LEFT JOIN watchlist AS w ON w.titel_id = t.id
            LEFT JOIN titel_genres AS tg ON tg.titel_id = t.id
            LEFT JOIN genres AS g ON g.id = tg.genre_id
            GROUP BY t.id
            ORDER BY t.name COLLATE NOCASE, t.id
        """).fetchall()

    zeilen = []
    for titel_id, name, art, jahr, genres, minuten, wert, gemerkt, gesehen, sterne in titel:
        # Texte für HTML maskieren und fehlende Angaben mit einem Strich anzeigen.
        dauer = f"{minuten} Min." if minuten is not None else "–"
        bewertung = f"{wert:.1f}".replace(".", ",") if wert is not None else "–"
        beschreibung = f"{escape(name)} ({escape(art.capitalize())}, {jahr or 'ohne Jahr'})"
        zeilen.append(f"""
            <tr data-art="{escape(art)}" data-id="{titel_id}">
                <th scope="row"><label class="titel">
                    <input type="checkbox" name="watchlist" value="{titel_id}" autocomplete="off"
                           aria-label="Watchlist: {beschreibung}"
                           {'checked' if gemerkt else ''}>
                    <span>{escape(name)}</span>
                </label></th>
                <td><span class="art">{escape(art.capitalize())}</span></td>
                <td>{jahr if jahr is not None else "–"}</td>
                <td>{escape(genres or "–")}</td>
                <td>{dauer}</td>
                <td class="status">
                    <label>
                        <input type="checkbox" name="gesehen" value="{titel_id}" autocomplete="off"
                               aria-label="Gesehen: {beschreibung}" {'checked' if gesehen else ''}>
                        <span>Gesehen</span>
                    </label>
                </td>
                <td class="rang" data-wert="{sterne if sterne is not None else ''}">
                    <span>Meine Sterne</span>
                    <div class="sterne" role="radiogroup" aria-label="Meine Sterne: {beschreibung}">
                        {sterne_auswahl(titel_id, sterne)}
                    </div>
                </td>
                <td class="{'fehlt' if wert is None else ''}">{bewertung}</td>
            </tr>""")

    vorlage = (ORDNER / "index.html").read_text(encoding="utf-8")
    return vorlage.replace("<!-- TITEL -->", "".join(zeilen)).encode("utf-8")


class Anfrage(BaseHTTPRequestHandler):
    def do_PUT(self):
        self.watchlist_aendern(True)

    def do_DELETE(self):
        self.watchlist_aendern(False)

    def watchlist_aendern(self, aktiv):
        treffer = re.fullmatch(r"/(watchlist|gesehen|sterne)/([0-9]{1,18})", self.path)
        if not treffer:
            self.send_error(404)
            return

        # Setzen und Entfernen sind auch bei wiederholten Anfragen eindeutig.
        titel_id = int(treffer[2])
        if treffer[1] == "sterne":
            if not aktiv or self.headers.get("Content-Length") != "1":
                self.send_error(400)
                return
            wert = self.rfile.read(1)
            if not re.fullmatch(rb"[0-5]", wert):
                self.send_error(400)
                return
            sterne = int(wert)

        try:
            with closing(sqlite3.connect(DATENBANK, uri=True)) as db:
                db.execute("PRAGMA foreign_keys = ON")
                if treffer[1] == "sterne":
                    ergebnis = db.execute(
                        "UPDATE watchlist SET sterne = ? WHERE titel_id = ? AND gesehen = 1",
                        (sterne, titel_id),
                    )
                    if not ergebnis.rowcount:
                        self.send_error(404)
                        return
                elif treffer[1] == "gesehen":
                    # Der Status gehört zum Watchlist-Eintrag, nicht zum Katalog.
                    ergebnis = db.execute(
                        "UPDATE watchlist SET gesehen = ? WHERE titel_id = ?", (aktiv, titel_id)
                    )
                    if not ergebnis.rowcount:
                        self.send_error(404)
                        return
                elif aktiv:
                    db.execute("INSERT OR IGNORE INTO watchlist (titel_id) VALUES (?)", (titel_id,))
                else:
                    db.execute("DELETE FROM watchlist WHERE titel_id = ?", (titel_id,))
                db.commit()
        except sqlite3.IntegrityError:
            self.send_error(404)
            return
        except sqlite3.Error:
            self.send_error(500)
            return
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        # Nur die Ansicht und ihre Gestaltung ausliefern, keine Datenbankdateien.
        pfad = urlsplit(self.path).path
        if pfad == "/":
            inhalt = titelliste()
            typ = "text/html; charset=utf-8"
        elif pfad == "/stil.css":
            inhalt = (ORDNER / "stil.css").read_bytes()
            typ = "text/css; charset=utf-8"
        elif pfad == "/kino.svg":
            inhalt = (ORDNER / "kino.svg").read_bytes()
            typ = "image/svg+xml"
        else:
            self.send_error(404)
            return

        self.send_response(200)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(inhalt)))
        self.end_headers()
        self.wfile.write(inhalt)


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 8000), Anfrage) as server:
        watchlist_anlegen()
        print("Titelliste: http://127.0.0.1:8000", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
