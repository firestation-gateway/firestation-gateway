# Konfiguration

Das Firestation Gateway wird über eine YAML-Datei konfiguriert,
standardmäßig `config.yaml` im Arbeitsverzeichnis (bei der Installation
`/opt/firestation-gateway/config.yaml`).

{{generated_note}}

## Aufbau

Die Datei besteht aus drei Teilen:

- **`producers`** (Erzeuger) erkennen Ereignisse, z. B. einen aktiven
  Eingang.
- **`consumers`** (Empfänger) führen Aktionen aus, z. B. eine SDS senden.
- **`routes`** (Routen) verbinden ein Ereignis eines Erzeugers mit einer oder
  mehreren Aktionen von Empfängern.

```yaml
version: 2

producers:
  - name: RWM
    type: genius
    params:
      line: 22

consumers:
  - name: Tetracontrol
    type: tetracontrol
    params:
      url: "http://192.168.1.10"
      token: !secret tetracontrol_token

routes:
  - producer: RWM
    event: alarm
    actions:
      - consumer: Tetracontrol
        params:
          type: callout
          dest: "1234567"
          text: "F-RWM Fwh Musterstadt"
```

### Erzeuger und Empfänger

| Schlüssel | Pflicht | Beschreibung |
|---|---|---|
| `name` | ja | Eindeutiger Name, wird in den Routen verwendet. Erscheint auch im Log. |
| `type` | ja | Typ, siehe [Erzeuger-Typen](#erzeuger-typen) und [Empfänger-Typen](#empfänger-typen). |
| `params` | je nach Typ | Parameter des Typs. |

Die Namen müssen über alle Erzeuger und Empfänger eindeutig sein.

### Routen

| Schlüssel | Pflicht | Beschreibung |
|---|---|---|
| `producer` | ja | Name des Erzeugers. |
| `event` | ja | Ereignis des Erzeugers, z. B. `alarm`. Welche Ereignisse es gibt, steht beim jeweiligen Erzeuger-Typ. |
| `actions` | ja | Liste der Aktionen (mindestens eine). |
| `enabled` | nein | `false` schaltet die ganze Route ab. Standard: `true`. |
| `description` | nein | Beschreibung, erscheint im Log. |

Eine Aktion besteht aus:

| Schlüssel | Pflicht | Beschreibung |
|---|---|---|
| `consumer` | ja | Name des Empfängers. |
| `params` | je nach Typ | Parameter der Aktion, siehe „Parameter einer Aktion“ beim Empfänger-Typ. |

Ein Ereignis kann beliebig viele Aktionen auslösen, auch mehrere beim selben
Empfänger (z. B. zwei SDS an verschiedene Ziele). Es kann auch mehrere Routen
für dasselbe Ereignis geben.

### Routen und Aktionen abschalten

`enabled: false` gibt es auf zwei Ebenen:

```yaml
routes:
  # ganze Route abgeschaltet: keine Aktion wird ausgeführt
  - producer: RWM
    event: selftest
    enabled: false
    description: "Selbsttest-SDS vorübergehend aus"
    actions:
      - consumer: Tetracontrol
        params: {dest: "1234567", text: "Funktionsprüfung RWM"}

  # Route aktiv, nur die SDS ist abgeschaltet
  - producer: RWM
    event: alarm
    actions:
      - consumer: Connect
        params: {keyword: "F-RWM"}
      - consumer: Tetracontrol
        params: {enabled: false, dest: "1234567", text: "F-RWM"}
```

Auch abgeschaltete Routen und Aktionen werden vollständig geprüft.

## Wichtige Hinweise

### Kennungen in Anführungszeichen

Kennungen wie ISSI/GSSI, RIC und Postleitzahlen **müssen** in
Anführungszeichen stehen. Ohne Anführungszeichen liest YAML sie als Zahl und
verändert sie: aus `0123456` wird `42798` (oktal), aus `0000000` wird `0`.
Solche Werte werden deshalb mit einer Fehlermeldung abgelehnt.

```yaml
dest: "0123456"   # richtig
dest: 0123456     # Fehler
```

### Zugangsdaten (Secrets)

Tokens und Passwörter gehören in eine eigene Datei `secrets.yaml` im selben
Verzeichnis wie die Konfiguration (oder eine Datei, die mit `--secrets`
angegeben wird). In der Konfiguration werden sie mit `!secret <name>`
referenziert:

```yaml
# config.yaml
params:
  token: !secret tetracontrol_token
```

```yaml
# secrets.yaml
tetracontrol_token: "geheim"
```

So kann die Konfiguration angezeigt und weitergegeben werden, ohne die
Zugangsdaten preiszugeben. Die Datei sollte nur für den Benutzer des Gateways
lesbar sein, sonst gibt es eine Warnung:

```sh
chmod 600 secrets.yaml
```

Werte direkt in der Konfiguration sind weiterhin erlaubt.

### Simulierte Eingänge

Mit `line: -1` wird ein Eingang simuliert. Er ist aktiv, solange die Datei
`/tmp/firestation_gw_<name>_active` existiert (Name in Kleinbuchstaben).
So lassen sich Routen ohne Hardware testen:

```sh
touch /tmp/firestation_gw_rwm_active   # Eingang aktiv
rm /tmp/firestation_gw_rwm_active      # Eingang inaktiv
```

Zusammen mit `testmode: true` bei den Empfängern werden dabei keine echten
Alarme ausgelöst.

## Befehle

| Befehl | Beschreibung |
|---|---|
| `firestation-gw --check-config --config config.yaml` | Konfiguration prüfen, ohne das Gateway zu starten. Alle Fehler werden mit ihrer Fundstelle gemeldet. |
| `firestation-gw --generate-config` | Beispielkonfiguration ausgeben. |
| `firestation-gw --migrate-config --config config.yaml` | Konfiguration im alten Format (Version 1) umwandeln. Legt eine Sicherung an und verschiebt die Tokens nach `secrets.yaml`. |
| `firestation-gw --schema` | Alle Typen mit ihren Parametern als JSON-Schema ausgeben (auch die von installierten Erweiterungen). |

Mit einer ungültigen Konfiguration startet das Gateway nicht.

### Altes Format (Version 1)

Dateien ohne `version` im alten Format (Aktionen im Abschnitt `events` der
Empfänger) werden weiterhin gelesen, beim Start erscheint aber eine Warnung.
Mit `--migrate-config` werden sie umgewandelt. Kommentare gehen dabei
verloren, sie bleiben in der Sicherung erhalten.

## Betrieb

- **Beenden:** Beim Stoppen des Dienstes (`systemctl stop`/`restart`)
  werden zuerst die Erzeuger beendet. Ereignisse, die schon bei einem
  Empfänger warten (z. B. ein Alarm kurz vor dem Neustart), werden noch
  abgearbeitet – höchstens 30 s lang.
- **Überwachung:** Das Gateway prüft jede Sekunde, ob alle Erzeuger und
  Empfänger arbeiten. Fällt einer aus oder hängt er (z. B. ein blockierter
  GPIO-Zugriff, ein Empfänger länger als 300 s mit einem Ereignis
  beschäftigt), beendet sich das Gateway mit einem Fehler im Log und
  systemd startet es neu.
- **Neu laden:** Nach einer Änderung der Konfiguration kann sie ohne
  Neustart des Dienstes neu geladen werden:
  `sudo systemctl reload firestation-gateway` (die Weboberfläche macht
  das nach dem Speichern automatisch).
  Eine ungültige Konfiguration wird nicht übernommen, das Gateway läuft mit
  der bisherigen weiter (Fehler im Log und in der Statusdatei). Während des
  Neuladens werden die Eingänge für einige Sekunden nicht abgefragt.
- **Statusdatei:** Das Gateway schreibt seinen Zustand, die letzten
  Ereignisse und Zustellungen nach `status.json` (mit systemd in
  `/run/firestation-gateway/`, sonst neben der Konfiguration; Option
  `--status-file`). Die Weboberfläche zeigt diese Datei an.
- **Watchdog:** Mit `Type=notify` und `WatchdogSec=` in der systemd-Unit
  startet systemd das Gateway auch dann neu, wenn es vollständig hängt.
- **Wiederholungen:** `tetracontrol` und `connect` wiederholen das Senden
  nach vorübergehenden Fehlern (siehe `retries` und `retry_delay`). Erst
  wenn alle Wiederholungen fehlschlagen, steht ein Fehler im Log.

## Weboberfläche

Die Weboberfläche (`firestation-gw-web`) zeigt den Zustand des Gateways,
die letzten Ereignisse und Zustellungen sowie das Log an. Sie läuft als
eigener Dienst; fällt sie aus, werden Alarme trotzdem weitergeleitet.

- Das Passwort wird bei der Installation festgelegt und kann in der
  Oberfläche unter „Passwort“ geändert werden. Dabei werden alle anderen
  Anmeldungen abgemeldet.
- Ohne Passwort startet die Oberfläche nicht. Neu setzen auf dem Gerät:
  `firestation-gw-web --config config.yaml --set-password`
- Nach 5 falschen Passwörtern wird die Anmeldung für 60 s gesperrt.
- **Konfiguration bearbeiten:** Erzeuger, Empfänger und Routen lassen
  sich unter „Konfiguration“ anlegen, ändern und löschen, Zugangsdaten
  unter „Zugangsdaten“. Jede Änderung wird vollständig geprüft, die
  bisherige Datei gesichert (die letzten 10, unter „Sicherungen“
  wiederherstellbar) und das Gateway lädt die Konfiguration neu.
  Kommentare in der Datei gehen beim Speichern über die Oberfläche
  verloren.
- Unter „Konfiguration → YAML“ kann die Datei auch direkt bearbeitet,
  hochgeladen oder heruntergeladen werden (ohne Zugangsdaten). Dabei
  bleiben Kommentare erhalten. „Nur prüfen“ prüft, ohne zu speichern.
- **Starten, Stoppen, Neu starten:** Auf der Statusseite lässt sich der
  Dienst des Gateways steuern. „Stoppen“ muss auf einer eigenen Seite
  bestätigt werden; solange das Gateway gestoppt ist, werden keine Alarme
  weitergeleitet, und jede Seite zeigt einen Hinweis. Das Installationsskript
  erlaubt dafür dem Benutzer des Gateways mit einer polkit-Regel
  (`/etc/polkit-1/rules.d/50-firestation-gateway.rules`) genau diese drei
  Aktionen für `firestation-gateway.service`, ohne `sudo`.
- Wurde die Datei zwischen Öffnen und Speichern auf dem Gerät geändert,
  wird nicht gespeichert; die Seite muss neu geladen werden.
- Adresse: `https://<name-des-pi>:8080`. Beim ersten Start wird ein
  selbstsigniertes Zertifikat erzeugt; der Browser warnt deshalb beim
  ersten Aufruf, die Ausnahme muss einmal bestätigt werden.

## Erzeuger-Typen

{{producers}}

## Empfänger-Typen

{{consumers}}

## Vollständiges Beispiel

Ausgabe von `firestation-gw --generate-config`:

```yaml
{{example}}
```
