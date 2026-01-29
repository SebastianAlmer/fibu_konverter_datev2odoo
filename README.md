# DATEV → Odoo Lohnjournal Import
Dieses Projekt konvertiert einen DATEV‑Lohnjournal (DTVF‑Export) in ein Odoo‑Importformat für **Journalbuchungen**.

## Für Buchhalter – Kurzüberblick
**Ziel:** Lohnbuchungen aus DATEV als eine Journalbuchung in Odoo importieren.

**Wichtig:**
- Odoo verlangt **ausgeglichene Buchungen** (Soll/Haben). Das erledigt das Script.
- Kostenstellen sollen **nur auf Aufwand/Ertrag** (z. B. 4xxx/5xxx) gesetzt werden – nicht auf Verbindlichkeiten.

## Odoo vorbereiten (einmalig)
1) **Journal anlegen**
   - Name: z. B. **Payroll**
   - Typ: **Sonstiges**
   - Sequenz‑Präfix: z. B. **HR**
   - Währung: **EUR** (bzw. Firmenwährung)

2) **Kostenstellen (optional)**
   - In Odoo heißen Kostenstellen **„Analytic Accounts“**.
   - Für die **Kostenverteilung** erwartet Odoo eine **interne ID** (nicht Name/Referenz).
   - Diese IDs müssen ins Mapping eingetragen werden (siehe unten).

## So funktioniert der Import
1) DATEV‑Exportdatei in `Datev Export/` ablegen
2) Script ausführen (siehe Beispiele)
3) Ergebnis liegt in `Odoo import/`
4) In Odoo über **Journalbuchungen (Misc. Operations)** importieren

## Beispiele (häufigste Fälle)
**Ohne Kostenstellen:**
```
python convert_datev_to_odoo.py "Datev Export/DTVF_....csv" --kst-mode none
```

**Mit Kostenstellen (Mapping):**
```
python convert_datev_to_odoo.py "Datev Export/DTVF_....csv" --kst-mode mapping --mapping "KST Mapping/kost1_mapping.csv" --analytic-value id
```

## Mapping für Kostenstellen (wichtig!)
Datei: `KST Mapping/kost1_mapping.csv`

Spalten:
- `kost1` = DATEV‑Kostenstelle
- `odoo_analytic_name` = Name in Odoo (optional)
- `odoo_analytic_code` = Referenz in Odoo (optional)
- `odoo_analytic_id` = **interne Odoo‑ID (wichtig!)**

**Hinweis:** In Odoo‑Online gibt es beim Export oft keine ID‑Spalte. Dann muss die ID manuell ermittelt werden (z. B. aus der URL der Kostenstelle).

## Was das Script macht
- Erstellt pro DATEV‑Zeile zwei Odoo‑Zeilen (Soll/Haben)
- Setzt Kostenstellen nur auf Aufwand/Ertrag (Standard: Konten mit Präfix 4,5,6,7,8)
- Schreibt das korrekte CSV‑Format für Odoo (inkl. Kostenverteilung als JSON)

## Dateien im Repo
- `convert_datev_to_odoo.py` – Konverter
- `Datev Export/` – DATEV‑Dateien (lokal)
- `Odoo import/` – fertige Odoo‑Importdateien (lokal)
- `KST Mapping/` – Kostenstellen‑Mapping

Wenn etwas im Import nicht funktioniert, liegt es meistens an:
- falscher Spaltenüberschrift in Odoo (Kostenverteilung)
- fehlenden Odoo‑IDs im Mapping
