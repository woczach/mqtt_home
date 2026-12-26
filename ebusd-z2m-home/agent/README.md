# Agent LLM sterujący piecem

Lokalny asystent językowy (LLM), który steruje ogrzewaniem i ciepłą wodą przez
**głos/tekst po polsku**. Działa na starym laptopie (wystarczy ~6 GB RAM) i **robi
dokładnie to, co robi kontener `frontend`**: czyta/zapisuje konfigurację przez REST
API frontendu. Sam **nie wysyła komend na MQTT ani nie pisze wprost do InfluxDB** —
zapisuje konfig, a istniejący kontroler (`controler/z2m_monitor.py`) go realizuje.

```
Ty (po polsku) ──▶ Ollama (mały model) ──▶ narzędzia (tools.py) ──▶ REST API frontendu
                                                                        │
                                                    PUT/GET /api/config, /api/status
                                                                        │
                                                    InfluxDB  ──▶ kontroler ──▶ piec/zawory
```

## 1. Wymagania sprzętowe (laptop 6 GB RAM)

Model 3B skwantyzowany (Q4) zajmuje ~2 GB RAM — zostaje spory zapas na system.
Zalecany model: **`qwen2.5:3b`** (dobrze rozumie polski i ma tool-calling).
Alternatywy: `llama3.2:3b`, `gemma2:2b`, `phi3:mini`. Model 7B (Q4 ~4.7 GB) na
5 GB wolnego RAM **nie** — braknie pamięci.

## 2. Instalacja (na laptopie)

```bash
# 1. Zainstaluj Ollama: https://ollama.com/download
#    (Linux): curl -fsSL https://ollama.com/install.sh | sh

# 2. Pobierz model
ollama pull qwen2.5:3b

# 3. Skopiuj katalog agent/ na laptop (albo całe repo) i załóż venv
cd ebusd-z2m-home/agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt          # tylko `requests`
```

Ollama po instalacji działa w tle na `http://127.0.0.1:11434` (uruchom `ollama serve`,
jeśli nie wystartował automatycznie).

## 3. Konfiguracja (zmienne środowiskowe)

| Zmienna | Domyślnie | Opis |
|---|---|---|
| `MODEL` | `qwen2.5:3b` | model w Ollamie |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | adres Ollamy |
| `FRONTEND_URL` | `http://192.168.0.230:5002` | adres REST API frontendu |

**Uwaga:** ustaw `FRONTEND_URL` na faktyczny adres hosta, na którym działa kontener
`frontend` (port 5002). Domyślnie `192.168.0.230` — sprawdź `infra/compose_mqtt_home.yml`.

```bash
export FRONTEND_URL=http://192.168.0.230:5002
```

## 4. Uruchomienie

```bash
# tryb interaktywny (rozmowa)
python3 agent.py

# jednorazowe polecenie
python3 agent.py "wyłącz piec na 30 minut"
python3 agent.py "cieplejsza woda na godzinę"
python3 agent.py "jaki jest stan pieca?"
```

Przykładowe polecenia, które agent rozumie:

- „wyłącz piec" → `turn_boiler_off`
- „okno otwarte, nie grzej przez 20 minut" → `turn_boiler_off(minutes=20, reason="okno otwarte")`
- „włącz piec / wróć do normy" → `turn_boiler_on`
- „dogrzej przez pół godziny" → `boost_heating(minutes=30)`
- „podnieś temperaturę wody do 50 stopni" → `set_water_temp(temp=50)`
- „ustaw 21 stopni w salonie" → `set_room_temperature(room="Salon", temp=21)`
- „co się dzieje?" → `get_status`

## 5. Jak to działa (szczegóły techniczne)

- **Narzędzia** (`tools.py`) wołają REST API frontendu:
  - `GET /api/config` / `PUT /api/config` — odczyt/zapis konfiguracji (walidacja po stronie frontendu, zapis do InfluxDB).
  - `GET /api/status` — temperatury pokoi, parametry pieca, woda, nadpisania.
- **Sekcja `manual`** (nowa, dodana do `libs/config.py`): `mode` ∈ {`auto`, `off`, `boost`},
  `until` (unix timestamp, `0` = bez wygaśnięcia), `reason`, `boost_settemp`.
  Kontroler respektuje ją w `decide()`:
  - `off` → `piec_off=1` (blokada palnika);
  - `boost` → `piec_off=0` i `settemp >= boost_settemp`;
  - `auto` → brak nadpisania.
  Bez tej sekcji auto-pętla kontrolera nadpisywałaby polecenia agenta po ~120 s.
- **Woda**: agent używa istniejącego nadpisania wody (`override_temp` + `override_until`).
- **Harmonogram**: `set_room_temperature` zmienia zadaną temperaturę **bieżącego** okresu
  (Morning/Day/Evening/Night). Trwała zmiana harmonogramu — przez panel frontendu.

### Zmiany w produkcyjnym kodzie (do przebudowania kontenera)

- `libs/config.py` — sekcja `manual` (defaults + walidacja + normalizacja).
- `libs/heating.py` — `decide(..., manual_config=None)` honoruje `manual`.
- `controler/z2m_monitor.py` — przekazuje `manual` do `decide()` + zapis w `decisions`.
- `frontend/web.py` — `GET /api/status` zwraca też `manual`.

Po zmianach przebuduj i wdróż obrazy: `cd ebusd-z2m-home && ./build.sh` i `cd infra && ./deploy.sh`.

## 6. Bezpieczeństwo i limity

- CWU: 30–60 °C; pokoje: 0/15–28 °C; zasilanie pieca: 40–75 °C.
- Narzędzia i walidacja po stronie frontendu pilnują limitów; agent dodatkowo ma je w system prompcie.
- **Test bez ryzyka**: kontroler wspiera `DRY_RUN=1` (loguje decyzje, nic nie publikuje).
  Możesz najpierw przetestować agenta z kontrolerem w trybie `DRY_RUN=1`, żeby zobaczyć,
  jakie decyzje by zapadły, zanim realnie wysterujesz piec.
- Opóźnienie: zmiany wchodzą w najbliższej pętli kontrolera (domyślnie do ~120 s).
  Można zmniejszyć `loop_interval_s` w `config/controller` (min 10 s) dla szybszej reakcji.

## 7. Rozwiązywanie problemów

- **„connection refused" do Ollamy** → uruchom `ollama serve`; sprawdź `OLLAMA_URL`.
- **„connection refused" do frontendu** → zły `FRONTEND_URL`; sprawdź, czy kontener frontend działa (`curl http://HOST:5002/healthz`).
- **Agent odpowiada, że narzędzie nie istnieje / błąd** → zaktualizuj Ollamę (`ollama pull qwen2.5:3b`); upewnij się, że model wspiera tool-calling.
- **Zmiana nie weszła** → poczekaj jedną pętlę kontrolera (~120 s) lub sprawdź `GET /api/config`, czy konfig się zapisał.
- **Złe dopasowanie pokoju/okresu** → używaj pełnych nazw (`Salon`, `Day`); `set_room_temperature` i tak normalizuje wielkość liter.
