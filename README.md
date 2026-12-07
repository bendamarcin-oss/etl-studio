# ETL Studio

Aplikacja do budowania przepływów ETL z komponentów na kanwie (w stylu SSIS):
źródła (REST API, WWW, pliki, bazy SQL) → transformacje → cele.

Koncepcja i architektura: dokument „Koncepcja: wizualny edytor przepływów ETL”.

## Stan: etap 0

Model przepływu w JSON i silnik uruchamiany z linii poleceń. Edytor wizualny (React Flow) to etap 1.

```bash
uv sync
uv run etl-studio validate examples/zamowienia.json
uv run etl-studio run examples/zamowienia.json
uv run etl-studio components   # komponenty i ich JSON Schema (dla edytora)
uv run pytest
```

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
