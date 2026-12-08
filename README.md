# ETL Studio

Aplikacja do budowania przepływów ETL z komponentów na kanwie (w stylu SSIS):
źródła (REST API, WWW, pliki, bazy SQL) → transformacje → cele.

Koncepcja i architektura: dokument „Koncepcja: wizualny edytor przepływów ETL”.

## Stan: etap 1

- Etap 0: model przepływu w JSON i silnik uruchamiany z linii poleceń.
- Etap 1: edytor wizualny w przeglądarce (React Flow) i API serwera (FastAPI).

### Edytor

```bash
uv sync
cd web && npm install && npm run build && cd ..
uv run etl-studio-server --flows examples   # http://127.0.0.1:8000
```

W edytorze: przeciągnij komponent z palety na kanwę, połącz porty, kliknij węzeł i ustaw
konfigurację w panelu po prawej. „Sprawdź” waliduje przepływ, „Uruchom” wykonuje go i pokazuje
liczbę wierszy na każdym połączeniu; kliknięcie połączenia otwiera podgląd danych (do 100 wierszy).
Przepływy zapisują się jako pliki JSON w katalogu podanym w `--flows` (domyślnie `./flows`).

Tryb deweloperski z przeładowaniem: `uv run etl-studio-server` w jednym terminalu i
`cd web && npm run dev` w drugim (Vite przekierowuje `/api` na port 8000).

### Linia poleceń

```bash
uv run etl-studio validate examples/zamowienia.json
uv run etl-studio run examples/zamowienia.json
uv run etl-studio components   # komponenty i ich JSON Schema (dla edytora)
uv run pytest
```

### API

| Metoda | Ścieżka | Opis |
| --- | --- | --- |
| GET | `/api/components` | komponenty, porty i JSON Schema konfiguracji |
| GET | `/api/flows` | lista zapisanych przepływów |
| GET / PUT | `/api/flows/{id}` | odczyt i zapis przepływu |
| POST | `/api/validate` | walidacja przepływu bez uruchamiania |
| POST | `/api/run` | uruchomienie, statystyki węzłów i podgląd danych na portach |

## Model przepływu

Przepływ to graf: `nodes` (komponent + konfiguracja + pozycja na kanwie) i `edges`
łączące porty w formacie `węzeł.port`. Przykład: [`examples/zamowienia.json`](examples/zamowienia.json).

## Komponenty

| Typ | Kategoria | Porty |
| --- | --- | --- |
| `source.inline` | źródło | → out |
| `source.csv` | źródło | → out |
| `source.rest` | źródło (paginacja page/cursor, ponowienia przy 429/5xx) | → out |
| `transform.filter` | transformacja (warunek SQL) | in → out |
| `transform.select` | transformacja (wybór, zmiana nazw) | in → out |
| `transform.derive` | transformacja (kolumny wyliczane SQL) | in → out |
| `transform.join` | transformacja | left, right → out |
| `transform.aggregate` | transformacja (group by + agregaty SQL) | in → out |
| `target.csv`, `target.parquet` | cel | in → |
| `target.sqlite` | cel (append/replace/upsert) | in → |

Nowy komponent = klasa dziedzicząca po `Component` z modelem `Config` (pydantic → JSON Schema
dla formularza w edytorze), portami i metodą `execute`, oznaczona `@register`.

## Silnik

1. Walidacja przed uruchomieniem: typy komponentów, konfiguracja, porty, niepodłączone wejścia, cykle.
2. Kolejność topologiczna.
3. Dane płyną jako `polars.LazyFrame`; wynik każdego portu jest materializowany, co daje
   liczbę wierszy na każdym połączeniu. Błąd komponentu kończy przebieg, kolejne węzły są pomijane.
