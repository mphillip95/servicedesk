# Servicedesk für ERPNext

Ticketsystem als App für ERPNext v15: Tickets, Kundenportal, Zeiterfassung mit Uhr, Kundenauswertung als PDF und Gerätesynchronisierung aus Tactical RMM.

Die App baut auf dem ERPNext-Doctype **Issue** auf. SLAs, E-Mail-Eingang, Zuweisungsregeln und Timesheets von ERPNext funktionieren damit weiter.

## Installation

```bash
bench get-app https://github.com/mphillip95/servicedesk
bench --site DEINE-SEITE install-app servicedesk
bench build --app servicedesk
bench restart
```

Vorher ein Backup anlegen: `bench --site DEINE-SEITE backup --with-files`. Bei Docker (frappe_docker) muss die App ins Image gebaut werden.

## Einrichtung

1. Technikern die Rolle **Support Team** geben. Ohne sie sieht auch ein System Manager keine Tickets.
2. Beim Mitarbeiter das Feld **Benutzer-ID** setzen, damit Zeiten dem richtigen Mitarbeiter zugeordnet werden.
3. In den **Servicedesk-Einstellungen** eine Standard-Tätigkeit wählen. Sie bestimmt den Stundensatz.
4. Am Kunden über **Servicedesk → Portalzugang anlegen** Zugänge vergeben.
5. Optional Tactical RMM verbinden (siehe unten).

## Tickets

| Status | Wird gesetzt |
|---|---|
| Neu | beim Anlegen |
| Zugewiesen | sobald es einen Verantwortlichen gibt |
| In Bearbeitung | sobald die Uhr startet |
| Geschlossen | durch Techniker oder Kunde, eine Kundenantwort öffnet das Ticket wieder |

Arten: Incident, Major Incident, Service Request, Change Request, Task, Ticket. Welche davon Kunden wählen können, steht am jeweiligen **Issue Type**.

Der ERPNext-Status (`Open`/`Closed`) läuft im Hintergrund mit, weil SLA und E-Mail-Eingang ihn brauchen.

## Zeiterfassung

**Jetzt bearbeiten** startet die Uhr, **Uhr stoppen** beendet sie. Pro Benutzer läuft genau eine Uhr. Wer auf einem anderen Ticket startet, stoppt die alte automatisch.

Jede Zeit landet als Zeile in einem Timesheet-Entwurf je Mitarbeiter und Kunde (pro Tag, Woche oder Monat). Änderungen im Timesheet kommen zum Ticket zurück. Gebuchte Zeiten sind gesperrt. Kann eine Zeit nicht übertragen werden, etwa wegen einer Überschneidung, bleibt sie am Ticket gespeichert und der Grund steht daneben.

## Kundenportal

Unter `/servicedesk`. Kunden sehen alle Tickets ihrer Firma, auch die von Kollegen. Nicht sichtbar sind Kommentare, Zeiten, E-Mails an Dritte und Anhänge, die nicht ausdrücklich mitgeschickt wurden.

## Kundenauswertung

**Servicedesk Customer Report** anlegen, Kunde und Zeitraum wählen, optional nach Ticketart filtern, **PDF öffnen**. Enthalten sind alle Tickets, die im Zeitraum gemeldet oder bearbeitet wurden, samt Zeiteinträgen. Die Texte der Zeiteinträge sind im PDF für den Kunden lesbar.

## Tactical RMM

API-Schlüssel eines Benutzers mit Leserechten auf Agents eintragen. Alle 15 Minuten werden die Clients gelesen, geschrieben wird im RMM nichts. RMM-Kunden mit gleichem Namen werden automatisch zugeordnet, die übrigen in den Einstellungen von Hand.

## Entwicklung

```bash
bench --site test_site run-tests --app servicedesk
```

Lizenz: GPL-3.0
