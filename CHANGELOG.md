# Changelog

Tutte le modifiche rilevanti di Simi-is-Back OMV. Il formato segue
[Keep a Changelog](https://keepachangelog.com/it-IT/1.1.0/) e le versioni seguono
[Semantic Versioning](https://semver.org/lang/it/): MAJOR per modifiche incompatibili
(dati o configurazione), MINOR per nuove funzioni, PATCH per correzioni.

## [Non rilasciato]

### Aggiunto
- Pagina **Etichette** (solo amministratori): si cambiano i testi di menu, titoli, colonne, pulsanti,
  note, stati e anomalie. Le modifiche valgono per tutti gli utenti e anche in Excel, CSV e PDF; un
  campo vuoto riporta il testo originale. L'importazione dei file non ne risente (migrazione 6).
- Elenco iniziale di 30 comuni con la zona tariffaria: le nuove installazioni partono con le zone
  già impostate. Gli elenchi esistenti non vengono toccati.
- Test sui casi limite del calcolo: trasferte, viaggi, formazione ricevuta, cambio di sede,
  export a cavallo di due mesi, turni oltre la mezzanotte.
- Test sui costi del personale con tabulati PDF generati al volo (nessun dato reale), su
  backup e ripristino, gruppi e zone.
- Soglie di copertura nella CI: 80% complessivo, 90% su `calcolo.py` e `costi.py`.
- Dependabot: PR settimanali per le dipendenze Python, mensili per GitHub Actions e
  immagine Docker.
- Rilasci: un tag `vX.Y.Z` deve coincidere con `app/version.py`; la CI pubblica l'immagine
  con i tag `X.Y.Z` e crea il rilascio GitHub con le note di questo file.
- Pagina **Lavoratori** divisa in «Con ore SIMI» e «Senza ore SIMI»; ai soli amministratori
  il secondo elenco mostra anche il costo del personale.
- Costi dei dipendenti senza ore SIMI con totale proprio in dashboard, report, Excel e PDF, e
  motivo (nessuna ora nel mese oppure export SIMI non caricato).
- **Report** per gruppo: si sceglie un gruppo e pagina, Excel e PDF contano solo i suoi
  lavoratori, per un mese o per l'intero anno.

### Modificato
- **Costi del personale**: il costo di ogni dipendente è ora la riga «H01 COSTO TOTALE DEL MESE» del
  PDF; «G TOTALI GENERALI» si usa solo se H01 manca, e l'app lo segnala al caricamento. La colonna si
  chiama «Costo totale del mese». I mesi già caricati conservano la cifra G: per aggiornarli va
  ricaricato il PDF con «Sostituisci».
- La differenza tra importi calcolati e costi con ore SIMI si chiama ora **Margine operativo** in
  pagine, Excel e PDF e non compare più tra le anomalie, che segnalano solo i dati mancanti. In
  dashboard non ha più il colore verde o rosso. Il calcolo non cambia.
- **Gruppi**: si può scegliere qualsiasi lavoratore presente nell'app, anche chi compare solo nei
  costi del personale, nelle note spese o in un altro gruppo.
- **Lavoratori** elenca tutti i lavoratori presenti nell'app: in «Senza ore SIMI» entrano anche chi
  compare solo nelle note spese o nei gruppi e chi ha ore solo in anni diversi da quello scelto.
  La colonna «Presente in» dice da dove arriva il nome.
- Etichette uniformi: «Costo con ore SIMI» e «Costo senza ore SIMI» al posto di «SIMI
  conteggiato» e «non SIMI escluso»; «Dati caricati» al posto di «Copertura».
- I comuni italiani fuori dalla Sardegna senza una zona assegnata usano la tariffa SS-NU invece
  della predefinita del mese, anche nei mesi già caricati. Zone e scelte manuali hanno la
  precedenza.
- La «Formazione ricevuta» presente nell'export SIMI ora conta come ore lavorate e retribuite,
  anche nei mesi già caricati. Si esclude mese per mese, o per i nuovi mesi da Impostazioni,
  togliendo la spunta «Formazione ricevuta retribuita» (migrazione 5).
- Un lavoratore scritto in modi diversi negli export («ANNA BIANCHI» e «Anna Bianchi») è una
  sola persona in riepiloghi, dashboard, scheda e trasferte; le scelte manuali valgono per tutte
  le grafie.
- La scheda lavoratore somma le matricole con lo stesso nome nel PDF dei costi, come il report.

## [1.3.0] - 2026-12-17

### Aggiunto
- Sezione **Costi**: import del file Excel mensile delle note spese (un foglio per
  dipendente), riepiloghi per dipendente e per categoria, esportazione Excel.
  Rimborsabile 0 = spesa pagata dall'azienda; altrimenti anticipata dal dipendente e
  rimborsata in busta paga. IBAN e codice fiscale non vengono salvati.

### Modificato
- La sezione dei tabulati PDF si chiama ora **Costi del personale**.
- CI di nuovo sui runner GitHub `ubuntu-latest`.

## [1.2.0] - 2026-12-16

### Modificato
- `main.py` diviso in router per area; un solo confronto costi PDF / importi SIMI.
- Migrazioni dello schema versionate (tabella `schema_versione`) con backup automatico
  prima di ogni aggiornamento; i backup di versioni precedenti vengono aggiornati al
  ripristino.
- Tariffe salvate in centesimi.
- Membri dei gruppi abbinati per nome normalizzato (maiuscole, accenti e spazi non
  contano più).

## [1.1.0] - 2026-12-16

### Sicurezza
- Sessioni revocate al cambio o alla reimpostazione della password.
- Report Excel protetto dall'iniezione di formule.
- Password SMTP cifrata con una chiave dedicata.
- Container eseguito come utente non root (PUID/PGID).

### Modificato
- Un'unica configurazione SMTP per riepiloghi e recupero password.
- Solo gli amministratori possono sostituire un mese già importato.
- Backup in una cartella configurabile (`RIEPILOGHI_BACKUP_DIR`) con rotazione; durante il
  ripristino le altre richieste ricevono 503.
- Dipendenze fissate, HEALTHCHECK, proxy headers, log a rotazione.

### Rimosso
- Codice mai eseguito (JWT, Alembic, PostgreSQL, rotta `/admin`) e documentazione obsoleta.

## [1.0.7] - 2026-12-13

Ultima versione prima della revisione del codice.

[Non rilasciato]: https://github.com/cristianoetzo/Simi-is-Back-OMV/compare/v1.3.0...HEAD
[1.3.0]: https://github.com/cristianoetzo/Simi-is-Back-OMV/releases/tag/v1.3.0
