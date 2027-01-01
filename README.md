# Servicedesk für ERPNext

Ticketsystem als App für ERPNext v15: Tickets, Kundenportal, E-Mail, Zeiterfassung mit Uhr, Wartungsverträge, Wissensdatenbank mit Obsidian-Abgleich, Kundenauswertung als PDF sowie Geräte, Alarme und Schwachstellenprüfung über Tactical RMM.

Die App baut auf dem ERPNext-Doctype **Issue** auf. SLAs, E-Mail-Eingang, Zuweisungsregeln und Timesheets von ERPNext funktionieren damit weiter.

## Installation

```bash
bench get-app https://github.com/mphillip95/servicedesk.git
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
5. Support-Postfach einrichten (siehe E-Mail).
6. Unter **Support Settings → Pause SLA On** den Status `On Hold` eintragen, wenn SLAs beim Warten auf Kunden pausieren sollen.
7. Optional Tactical RMM, Schwachstellenprüfung und Obsidian verbinden (siehe unten).

## Tickets

| Status | Wird gesetzt |
|---|---|
| Neu | beim Anlegen |
| Zugewiesen | sobald es einen Verantwortlichen gibt |
| In Bearbeitung | sobald die Uhr startet |
| Wartet auf Kunde | von Hand, mit einer Antwort oder beim Einholen einer Freigabe. Eine Kundenantwort beendet das Warten |
| Geschlossen | durch Techniker oder Kunde, eine Kundenantwort öffnet das Ticket wieder |

Arten: Incident, Major Incident, Service Request, Change Request, Task, Ticket. Welche davon Kunden wählen können, steht am jeweiligen **Issue Type**.

Der ERPNext-Status (`Open`/`On Hold`/`Closed`) läuft im Hintergrund mit, weil SLA und E-Mail-Eingang ihn brauchen.

**Freigaben:** Change Requests brauchen eine Freigabe, bevor die Uhr startet. Der Kunde gibt im Portal frei, oder ein Techniker gibt selbst frei. Weitere Arten lassen sich am **Issue Type** umstellen.

**Verknüpfte Tickets:** Über das Feld für das übergeordnete Ticket hängen Meldungen zur selben Ursache zusammen. Antworten und Schließen gehen auf Wunsch an alle.

**Zusammenführen:** Doppelte Tickets desselben Kunden lassen sich vereinen. Nachrichten, Dateien und Zeiten wandern ins Zielticket. Das geht nicht rückgängig.

**Checklisten** kommen aus Vorlagen, von Hand oder automatisch über die Ticketart. Vier Vorlagen sind dabei.

**Erinnern und schließen:** Wartet ein Ticket auf den Kunden, bekommt er nach 3 Tagen eine Erinnerung. Nach 10 Tagen schließt es sich. Beides ist einstellbar. Ohne zugestellte Erinnerung wird nie geschlossen.

**Ablaufendes:** Für Domains, Zertifikate, Lizenzen und Garantien entsteht rechtzeitig ein Ticket, ebenso vor dem Ende eines Wartungsvertrags. Bei Zertifikaten wird das Datum täglich vom Server gelesen, alle anderen Daten werden von Hand eingetragen.

**Wiederkehrende Tickets** und **Textbausteine** haben eigene Listen im Servicedesk-Arbeitsbereich. Ein wiederkehrendes Ticket wird erst neu angelegt, wenn das vorige geschlossen ist.

## E-Mail

Am besten ein eigenes Postfach wie `support@…` verwenden, kein persönliches: Jede eingehende Nachricht wird zum Ticket.

1. **Email Account** anlegen, Ein- und Ausgang aktivieren und **Append To** auf `Issue` stellen. Bei IMAP steht das Feld in der Zeile des Ordners.
2. Das Konto in den **Servicedesk-Einstellungen** als Support-Postfach wählen und dort das Postfach prüfen lassen.

Kunden bekommen eine Nachricht bei Eingang, Statuswechsel und Abschluss. Antworten sie per E-Mail, landet die Antwort im Ticket.

## Zeiterfassung

**Jetzt bearbeiten** startet die Uhr, **Uhr stoppen** beendet sie. Pro Benutzer läuft genau eine Uhr. Wer auf einem anderen Ticket startet, stoppt die alte automatisch.

Jede Zeit landet als Zeile in einem Timesheet-Entwurf je Mitarbeiter und Kunde (pro Tag, Woche oder Monat). Änderungen im Timesheet kommen zum Ticket zurück. Gebuchte Zeiten sind gesperrt. Kann eine Zeit nicht übertragen werden, etwa wegen einer Überschneidung, bleibt sie am Ticket gespeichert und der Grund steht daneben.

## Wartungsverträge

Ein **Servicedesk Contract** enthält ein Stundenkontingent pro Monat, Quartal, Jahr oder für die ganze Laufzeit, auf Wunsch mit Übertrag. Verrechenbare Zeiten zehren zuerst das Kontingent auf, erst der Rest wird verrechenbar ins Timesheet übertragen. Techniker werden vor dem Aufbrauchen gewarnt, Kunden sehen den Stand im Portal. 

## Abrechnung

Am Kunden **Servicedesk → Abrechnen** wählen. Der Rechnungsentwurf enthält offene verrechenbare Zeiten, fällige Vertragsgebühren und Material aus erledigten Einsätzen. Timesheet-Entwürfe bis zum Stichtag werden dabei gebucht. Die Rechnung selbst bleibt ein Entwurf. Steuern und Preise vor dem Buchen prüfen. Vorher in den Einstellungen den Artikel für Arbeitszeit wählen, am Vertrag Gebühr und Artikel.

Zeiträume einer Gebühr werden immer voll berechnet, nicht anteilig.

## Kundenportal

Unter `/servicedesk`. Kunden sehen alle Tickets ihrer Firma, auch die von Kollegen. Nicht sichtbar sind Kommentare, Zeiten, E-Mails an Dritte und Anhänge, die nicht ausdrücklich mitgeschickt wurden.

## App fürs Handy

Techniker und Kunden öffnen dieselbe Adresse `https://DEINE-SEITE/servicedesk/start` und melden sich an. Techniker (Rolle Support Team) landen in der Technikeransicht, Kunden bei ihren Tickets.

- **Android, Windows:** Im Hinweis auf **Installieren** tippen, oder im Browsermenü „App installieren“.
- **iPhone, iPad:** In Safari **Teilen → Zum Home-Bildschirm**.

Die Technikeransicht kann Tickets suchen, anlegen und übernehmen, die Uhr starten und stoppen, antworten, interne Notizen und Fotos anhängen, Checklisten abhaken und zeigt die nächsten Einsätze mit Karte und Telefon. Alles Übrige bleibt in ERPNext.

Die App braucht HTTPS und eine Internetverbindung. Auf dem Gerät wird nur eine Offline-Seite gespeichert, keine Tickets.

## Kundenauswertung

**Servicedesk Customer Report** anlegen, Kunde und Zeitraum wählen, optional nach Ticketart filtern, **PDF öffnen**. Enthalten sind alle Tickets, die im Zeitraum gemeldet oder bearbeitet wurden, samt Zeiteinträgen. Die Texte der Zeiteinträge sind im PDF für den Kunden lesbar.

Am Kunden lässt sich ein **monatlicher Servicebericht** einschalten. Er entsteht am 1. für den Vormonat und geht erst nach Freigabe oder sofort hinaus, je nach Einstellung. Im Portal verborgene Tickets sind nicht enthalten.

## Vor-Ort-Einsätze und Microsoft 365

Einsätze plant man im Ticket. Mit verbundenem Kalender erscheinen sie in Outlook. Verschiebt man sie dort, zieht ERPNext innerhalb von 15 Minuten nach und informiert den Kunden. Löscht man sie dort, wird der Techniker gewarnt, dem Kunden aber nicht automatisch abgesagt.

**Verbinden:**

1. Im [Entra Admin Center](https://entra.microsoft.com) unter **App-Registrierungen** eine App anlegen.
2. **API-Berechtigungen → Microsoft Graph → Anwendungsberechtigungen → `Calendars.ReadWrite`** hinzufügen und die Administratorzustimmung erteilen.
3. Unter **Zertifikate & Geheimnisse** einen geheimen Clientschlüssel erstellen.
4. Den Zugriff auf das eine Postfach beschränken. Ohne diesen Schritt darf die App in alle Kalender des Unternehmens schreiben. In der Exchange Online PowerShell, mit einer E-Mail-aktivierten Sicherheitsgruppe, in der nur dieses Postfach ist:

   ```powershell
   New-ApplicationAccessPolicy -AppId "ANWENDUNGS-ID" -PolicyScopeGroupId "servicedesk-kalender@firma.example" -AccessRight RestrictAccess -Description "Servicedesk"
   ```

   Microsoft bietet dafür inzwischen auch „RBAC for Applications“ an. Beides erfüllt den Zweck.

5. Verzeichnis-ID, Anwendungs-ID, Schlüssel, Techniker und Kalender in den **Servicedesk-Einstellungen → Termine** eintragen und **Kalender testen**.

**Buchung durch Kunden:** Kunden sehen im Ticket nur Zeiten, die zu den buchbaren Wochentagen passen und im Kalender samt Fahrtzeit frei sind. Voreingestellt sind Montag bis Mittwoch, 9 bis 12 und 13 bis 17 Uhr. Kunden erfahren nicht, warum eine Zeit belegt ist. ERPNext liest von fremden Terminen nur die Zeiten, nicht die Betreffs. Ist der Kalender nicht erreichbar, lässt sich nichts buchen. Abgeglichen wird der Kalender eines Technikers.

## Tactical RMM

API-Schlüssel eines Benutzers mit Leserechten auf Agents eintragen. Alle 15 Minuten werden die Clients gelesen, geschrieben wird im RMM nichts. RMM-Kunden mit gleichem Namen werden automatisch zugeordnet, die übrigen in den Einstellungen von Hand.

**Alarme als Tickets** (braucht zusätzlich das Recht *List Alerts*): Alarme, die länger als die eingestellte Zeit anstehen, werden zu Tickets. Gleiche Alarme desselben Geräts sammeln sich in einem Ticket. Erledigt sich der Alarm, bevor jemand das Ticket übernimmt, schließt es sich von selbst.

**Schwachstellen** (braucht *List Software*): Jede Nacht wird die installierte Software mit der [NVD](https://nvd.nist.gov) und der CISA-Liste ausgenutzter Lücken verglichen. Pro Kunde entsteht ein Ticket mit Geräten, Programmen und der Mindestversion. An die NVD gehen nur Produkt und Version, keine Kundendaten. Geprüft werden nur Programme aus der Liste **Servicedesk Software Product**. Windows-Updates gehören nicht dazu. Ein Treffer ist ein Hinweis, kein Beweis, und kein Treffer keine Garantie.

**Updates verteilen** (standardmäßig aus): Aus dem Schwachstellenticket oder der Programmversion lässt sich die neueste Version über Chocolatey auf ausgewählten Geräten installieren.

1. In Tactical RMM eine Rolle nur mit *List Software*, *Manage Software* und *List Pending Actions* anlegen, dazu einen Benutzer und einen eigenen API-Schlüssel.
2. In den Servicedesk-Einstellungen unter **Schwachstellen → Updates verteilen** einschalten und den Schlüssel eintragen.
3. Berechtigten Technikern die Rolle **Servicedesk Updates** geben.

Installiert werden nur Programme mit hinterlegtem Chocolatey-Paket, das nur ein System Manager ändern kann. Je Gerät läuft ein Update nach dem anderen, Server müssen einzeln ausgewählt werden. Danach wird die Softwareliste neu gelesen: „Aktualisiert“ heißt, dass die alte Version wirklich weg ist. Meldet sich ein Gerät nicht, wird das Update nicht doppelt gestartet, sondern als „Unklar“ markiert. Zuerst an einem einzelnen Gerät ausprobieren.

## Wissensdatenbank und Obsidian

Artikel entstehen in Obsidian oder aus einem Ticket (**Als Wissensartikel speichern**). Obsidian führt: Artikel mit einer Notiz werden dort bearbeitet.

1. Ordner `obsidian-plugin/servicedesk-wissen` nach `<Vault>/.obsidian/plugins/` kopieren und das Plugin aktivieren.
2. In ERPNext einen Benutzer nur mit der Rolle **Servicedesk Wissen** anlegen und API-Schlüssel erzeugen.
3. Im Plugin Adresse, `Schlüssel:Geheimnis` und Ordner eintragen.

Übertragen wird nur der gewählte Ordner. Kunden sehen eine Notiz erst mit `portal: true` in den Eigenschaften. Bilder werden nicht übertragen.

## Entwicklung

```bash
bench --site test_site run-tests --app servicedesk
```

Lizenz: GPL-3.0
