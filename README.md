# Speediance Gym Monster für Home Assistant (inoffiziell)

Liest deine Trainings aus dem Speediance-Account, berechnet Kennzahlen und legt
eigene Trainingsprogramme direkt am Gym Monster an.

> **Inoffiziell:** nutzt die nachgebaute Schnittstelle der Speediance-App
> (Basis: speediance-cli, MIT). Kann sich jederzeit ändern und widerspricht
> möglicherweise den Speediance-Nutzungsbedingungen. Nur für den eigenen Account.
> Getestet wurde die Schnittstelle bisher nur mit dem Gym Monster 1.

## Installation

1. Den Ordner `custom_components/speediance` nach `/config/custom_components/speediance`
   kopieren (z. B. mit dem Add-on **Studio Code Server** → Rechtsklick → Upload, oder per Samba).
2. Home Assistant neu starten.
3. **Einstellungen → Geräte & Dienste → Integration hinzufügen → „Speediance Gym Monster“**.
   - Region: **Auto** (probiert EU, dann Global)
   - Gerätetyp: vorerst **1** (siehe „Gym Monster 2“ unten)
   - Gewichtseinheit: wie in deiner Speediance-App eingestellt (**kg**)

Alternativ als eigenes GitHub-Repo anlegen und in HACS als „Benutzerdefiniertes Repository“ hinzufügen
(`hacs.json` liegt bei).

## Sensoren

| Sensor | Inhalt |
|---|---|
| Letztes Training | Titel; Attribute: Datum, Dauer, Volumen, Kalorien, training_id |
| Letztes Training Zeitpunkt | Zeitstempel |
| Tage seit letztem Training | z. B. für Erinnerungen |
| Trainings diese Woche | ab Montag |
| Volumen 7 Tage | bewegtes Gesamtgewicht |
| Trainingszeit 7 Tage | Minuten |
| Kalorien 7 Tage | kcal |
| Trainingsverlauf | Anzahl der letzten 28 Tage; Attribut `workouts` = komplette Liste (Zeitraum in den Optionen) |

## Aktionen

- `speediance.get_workouts` – Einheiten der letzten *n* Tage, mit `details: true` inkl. Sätzen,
  Wiederholungen und Gewichten (Telemetrie verdichtet auf min/max/Durchschnitt).
- `speediance.get_session` – eine Einheit im Detail.
- `speediance.get_library` – Übungsbibliothek mit IDs (Filter `search`, `muscle`).
- `speediance.create_program` – eigenes Programm anlegen, optional mit `date: today` am Gerät reservieren.

Beispiel (Entwicklerwerkzeuge → Aktionen, YAML-Modus):

```yaml
action: speediance.create_program
data:
  name: Oberkörper A
  date: today
  exercises:
    - id: 434
      title: Seated Dual-Handle Lat Pulldown
      sets:
        - {reps: 10, weight: 25, rest: 90}
        - {reps: 10, weight: 25, rest: 90}
        - {reps: 10, weight: 25, rest: 90}
```

Gewichte immer in **kg**. Beim ersten Programm bitte mit niedrigem Gewicht testen.

## Gym Monster 2

Der Gerätetyp des Gym Monster 2 ist noch nicht bekannt. **Das Auslesen der Trainings
funktioniert unabhängig davon.** Für Bibliothek/Programme:

1. `speediance.get_library` mit `device_type: 1`, dann `2`, `3` … aufrufen.
2. Der Typ, der Übungen liefert, die du auch in der App siehst, ist der richtige →
   in den Optionen der Integration eintragen.

## Verbindung mit Claude (MCP)

Damit Claude deine Trainings direkt lesen und Programme anlegen kann:

1. Diese beiden Skripte anlegen (Einstellungen → Automationen & Szenen → Skripte → YAML):

```yaml
speediance_trainings_abrufen:
  alias: Speediance Trainings abrufen
  description: >-
    Liefert die Gym-Monster-Trainings der letzten Tage inkl. Sätzen,
    Wiederholungen und Gewichten (kg) zur Auswertung.
  fields:
    days:
      description: Zeitraum in Tagen (Standard 28)
      selector: {number: {min: 1, max: 180}}
  sequence:
    - action: speediance.get_workouts
      data:
        days: "{{ days | default(28) }}"
        details: true
      response_variable: result
    - stop: fertig
      response_variable: result

speediance_uebungen_suchen:
  alias: Speediance Übungen suchen
  description: >-
    Sucht Übungen in der Gym-Monster-Bibliothek (englische Namen) und liefert
    deren IDs. Leere Suche liefert alle Übungen.
  fields:
    search: {description: Teil des Übungsnamens, selector: {text: {}}}
    muscle: {description: Muskelgruppe z. B. Pecs, Lats, Quads, selector: {text: {}}}
  sequence:
    - action: speediance.get_library
      data:
        search: "{{ search | default('') }}"
        muscle: "{{ muscle | default('') }}"
      response_variable: result
    - stop: fertig
      response_variable: result

speediance_programm_erstellen:
  alias: Speediance Programm erstellen
  description: >-
    Legt ein Trainingsprogramm am Gym Monster an. exercises ist eine Liste mit
    id (aus der Übungsbibliothek), title und sets (reps, weight in kg, rest in s).
  fields:
    name: {description: Programmname, required: true, selector: {text: {}}}
    exercises: {description: Übungsliste, required: true, selector: {object: {}}}
  sequence:
    - action: speediance.create_program
      data:
        name: "{{ name }}"
        exercises: "{{ exercises }}"
      response_variable: result
    - stop: fertig
      response_variable: result
```

2. Beide Skripte unter **Einstellungen → Sprachassistenten → Entitäten freigeben** für Assist freigeben.
3. Integration **„Model Context Protocol Server“** hinzufügen.
4. In Claude: **Einstellungen → Konnektoren → Benutzerdefinierten Konnektor hinzufügen**,
   URL `https://<deine-externe-HA-Adresse>/api/mcp` (z. B. über Nabu Casa).
