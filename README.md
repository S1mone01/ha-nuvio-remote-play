# Nuvio Sync & Remote per Home Assistant

Integrazione custom per Home Assistant OS che si collega a **Nuvio Sync** (`https://api.nuvio.tv/`, autenticazione Supabase JWT) e consente di visualizzare il *Continua a guardare* multi-profilo con thumbnail 16:9 e avviare la riproduzione su **Android TV** tramite `androidtv.adb_command`.

## Funzionalità principali

1. **Configurazione guidata (UI Config Flow)**
   - Login con email e password Nuvio (salva e rinnova automaticamente `access_token` e `refresh_token` senza memorizzare la password in chiaro).
   - Selezione dell'entità `media_player` Android TV di destinazione.
   - Intervallo di polling configurabile (default `300s`, modificabile anche dalle Opzioni).

2. **Gestione Multi-Profilo**
   - Legge automaticamente i profili dell'account tramite `POST /rest/v1/rpc/sync_pull_profiles`.
   - Crea un sensore dedicato per ogni profilo: `sensor.nuvio_continue_watching_<slug_nome_profilo>` (es. `sensor.nuvio_continue_watching_simone`).
   - Espone `sensor.nuvio_profiles` (con attributo `profiles`) e `select.nuvio_active_profile` per cambiare profilo al volo in dashboard.

3. **Thumbnail Episodi 16:9 & Cache condivisa**
   - Catena di priorità:
     1. Campo immagine diretto restituito da Nuvio Watch Progress.
     2. Per le serie TV (`content_type == "series"`), query a Cinemeta (`https://v3-cinemeta.strem.io/meta/series/<content_id>.json`) con ricerca nell'array `videos` per `video_id` / `season` + `episode` per estrarre `thumbnail` e titolo episodio.
     3. Fallback finale al `background` 16:9 da Cinemeta (usato sempre anche per i film per mantenere tutta la griglia in 16:9).
   - Cache in memoria + persistente su disco (`nuvio.metadata_cache`) keyed su `content_id + season + episode`, condivisa tra tutti i profili.

4. **Avvio riproduzione via ADB (`nuvio.play_item`)**
   - Invia a `androidtv.adb_command` il comando esatto per `com.nuvio.tv/.MainActivity`:
     ```bash
     am start -n com.nuvio.tv/.MainActivity -f 0x14000000 --es contentId "<id>" --es contentType "<movie|series>" --es videoId "<video_id>" [--ei season <s_num> --ei episode <e_num>] --es launchMode stream --es name "<titolo>"
     ```

## Installazione su Home Assistant OS

1. Copia la cartella `custom_components/nuvio` dentro `/config/custom_components/nuvio` (oppure aggiungi questo repository come *Custom Repository* in HACS).
2. Riavvia Home Assistant.
3. Vai su **Impostazioni → Dispositivi e servizi → Aggiungi integrazione → Nuvio Sync & Remote**.
4. Inserisci email, password, la Supabase Publishable/Anon Key di Nuvio, l'entità `media_player` della TV e l'intervallo di polling.

## Esempio Dashboard

Vedi [examples/lovelace_dashboard.yaml](examples/lovelace_dashboard.yaml).
