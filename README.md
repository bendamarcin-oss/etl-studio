# ETL Studio

Aplikacja do budowania przepływów ETL z komponentów na kanwie (w stylu SSIS):
źródła (REST API, WWW, pliki, bazy SQL) → transformacje → cele.

Koncepcja i architektura: dokument „Koncepcja: wizualny edytor przepływów ETL”.

## Szybki start (Windows, macOS, Linux)

Wystarczą **Git** i **uv** ([instalacja](https://docs.astral.sh/uv/getting-started/installation/)).
Edytor jest już zbudowany w paczce, więc Node.js nie jest potrzebny.

```powershell
git clone https://github.com/bendamarcin-oss/etl-studio
cd etl-studio
uv sync
uv run etl-studio-server --flows examples
```

Otwórz http://127.0.0.1:8765. Inny port: `--port 5050`. Przepływy, połączenia i historia
zapisują się w katalogu z `--flows` (domyślnie `./flows`), dane robocze w jego podkatalogu `.etl`.

### Docker

```bash
docker compose up -d      # http://localhost:8765, dane w ./data
```

## Co potrafi

- **Etap 0:** model przepływu w JSON i silnik uruchamiany z linii poleceń.
- **Etap 1:** edytor wizualny (React Flow): paleta, kanwa, formularze z JSON Schema, liczniki wierszy, podgląd danych.
- **Etap 2:** menedżer połączeń, bazy SQL (PostgreSQL, SQL Server, SQLite), strony WWW, Excel.
- **Etap 3:** przebiegi w tle (kolejka i worker), harmonogram cron w strefie Europe/Warsaw, historia przebiegów, Docker, CI.
- **Etap 4:** sortowanie, duplikaty, podział warunkowy, lookup, union, konwersja typów; strony renderowane JavaScriptem.

W edytorze: „Uruchom” wykonuje przepływ od razu i pokazuje dane na połączeniach (do testów).
„Uruchom w tle” zapisuje przepływ i dodaje go do kolejki. „Historia i harmonogram” pokazuje
przebiegi (status, czas, wiersze na węzłach, błędy) i pozwala ustawić harmonogram, np.
`30 7 * * 1-5` = w dni robocze o 7:30.

Harmonogram działa, dopóki działa serwer (`etl-studio-server`). Po restarcie przebiegi
przerwane w trakcie są oznaczane jako nieudane, a zaległe terminy uruchamiane raz.

## Praca w edytorze

Na starcie widać ekran **Przepływy**: wszystkie zapisane przepływy z rodzajem, harmonogramem (opis po polsku,
najbliższe uruchomienie, przełącznik włącz/wyłącz) i ostatnim przebiegiem (status, kiedy, ile trwał). Jest
wyszukiwarka, filtry (z harmonogramem, z błędem, dane, sterowanie) oraz akcje „Otwórz” i „▶ W tle”.
W **Edytorze** nazwę zmienia się na pasku; obok widać, czy są niezapisane zmiany. **Ctrl+S** zapisuje,
komunikaty pojawiają się w dymkach w prawym dolnym rogu. Identyfikator (nazwę pliku) ustala się
w panelu „Przepływ” po prawej przed pierwszym zapisem.

**Paleta** po lewej ma zakładki „Komponenty” i „Połączenia”. Wyszukiwarka (**Ctrl+K** albo `/`) nie zwraca
uwagi na wielkość liter ani polskie znaki („zlacz” znajdzie „Złączenie”), **Enter** dodaje pierwszy wynik,
**Esc** czyści pole. Sekcje zwija się kliknięciem nagłówka (stan jest zapamiętywany). Komponent dodaje się
przeciągnięciem na kanwę albo dwuklikiem (trafia na środek widoku).

## Rozwój edytora

Kod edytora jest w `web/` (wymaga Node.js 22+). Tryb deweloperski: `uv run etl-studio-server`
w jednym terminalu i `npm run dev` w `web/` w drugim (Vite przekierowuje `/api` na port 8765).
Po zmianach uruchom `npm run build` w `web/`: wynik trafia do `src/etl_studio/static`
i trzeba go zatwierdzić w repozytorium (CI to sprawdza).

## Linia poleceń

```bash
uv run etl-studio validate examples/zamowienia.json
uv run etl-studio run examples/zamowienia.json
uv run etl-studio components   # komponenty i ich JSON Schema (dla edytora)
uv run pytest
```

## API

| Metoda | Ścieżka | Opis |
| --- | --- | --- |
| GET | `/api/components` | komponenty, porty i JSON Schema konfiguracji |
| GET | `/api/flows` | lista zapisanych przepływów |
| GET / PUT | `/api/flows/{id}` | odczyt i zapis przepływu |
| GET / PUT / DELETE | `/api/connections[/{name}]` | połączenia (sekrety maskowane) |
| POST | `/api/connections/{name}/test` | test połączenia |
| POST | `/api/validate` | walidacja przepływu bez uruchamiania |
| POST | `/api/run` | uruchomienie od razu, statystyki węzłów, podgląd danych (do 1000 wierszy) i profil kolumn na portach; `?dry_run=true` pomija zapis do celów |
| POST | `/api/flows/{id}/runs` | dodanie zapisanego przepływu do kolejki |
| GET | `/api/runs?flow_id=` , `/api/runs/{id}` | historia przebiegów |
| GET / PUT / DELETE | `/api/flows/{id}/schedule` | harmonogram (`cron`, `timezone`, `enabled`) |

## Model przepływu

Przepływ to graf: `nodes` (komponent + konfiguracja + pozycja na kanwie) i `edges`
łączące porty w formacie `węzeł.port`. Przykład: [`examples/zamowienia.json`](examples/zamowienia.json).

## Komponenty

| Typ | Kategoria | Porty |
| --- | --- | --- |
| `source.inline` | źródło | → out |
| `source.csv` | źródło; plik albo wzorzec (`D:\wejscie\*.csv`) sklejający wiele plików, kolumna z nazwą pliku | → out |
| `source.excel` | źródło (arkusz .xlsx); wzorzec jak wyżej, „Pomiń wiersze na górze” dla nagłówków niżej | → out |
| `source.rest` | źródło (paginacja page/cursor, ponowienia przy 429/5xx, opcjonalne połączenie HTTP) | → out |
| `source.web` | źródło (selektory CSS, link „następna strona”, opcjonalnie renderowanie JavaScriptu, połączenie HTTP) | → out |
| `source.sql` | źródło (tabela albo zapytanie, połączenie SQL) | → out |
| `transform.filter` | transformacja (warunek SQL) | in → out |
| `transform.select` | transformacja (wybór, zmiana nazw) | in → out |
| `transform.derive` | transformacja (kolumny wyliczane SQL) | in → out |
| `transform.join` | transformacja | left, right → out |
| `transform.aggregate` | transformacja (group by + agregaty SQL) | in → out |
| `transform.sort` | sortowanie po wielu kolumnach | in → out |
| `transform.distinct` | usuwanie duplikatów (wszystkie kolumny albo wybrane) | in → out |
| `transform.split` | podział warunkowy (NULL trafia do `rest`) | in → match, rest |
| `transform.lookup` | dopisanie kolumn z referencji po kluczu, jak Lookup w SSIS | in, ref → match, no_match |
| `transform.union` | scalanie 2–4 wejść, brakujące kolumny jako NULL | in1, in2, in3?, in4? → out |
| `transform.cast` | konwersja typów: liczby z przecinkiem, daty z formatem | in → out |
| `target.csv`, `target.parquet` | cel (CSV: opcja „Dla Excela”, czyli UTF-8 z BOM) | in → |
| `target.excel` | cel .xlsx: tabela z filtrem, szerokości kolumn, zablokowany nagłówek; nowy plik albo podmiana jednego arkusza | in → |
| `target.sql` | cel (append/replace/upsert po kluczu, tworzy tabelę, połączenie SQL) | in → |
| `target.sqlite` | cel bez połączenia, do szybkich testów | in → |

Nowy komponent = klasa dziedzicząca po `Component` z modelem `Config` (pydantic → JSON Schema
dla formularza w edytorze), portami i metodą `execute`, oznaczona `@register`.

### Strony z JavaScriptem

Opcja „Renderuj JavaScript” w komponencie „Strona WWW” otwiera stronę w przeglądarce bez okna.
Kolejność: `ETL_BROWSER_PATH`, Chromium z `uv run playwright install chromium`, potem
zainstalowany Chrome albo Edge (na Windows Edge jest zawsze, więc zwykle nic nie trzeba instalować).
„Czekaj na element” wskazuje selektor, który musi się pojawić, zanim strona zostanie odczytana.

## Połączenia

Dane dostępu do baz (`sql`: PostgreSQL, SQL Server, SQLite) i API/stron (`http`: adres bazowy,
bearer, basic, klucz API) zapisuje się raz w panelu „Połączenia” i wskazuje w komponentach.
Plik: `<katalog przepływów>/.etl/connections.json`. API zwraca sekrety jako `********`.

**Hasła i tokeny na Windows** trafiają do **Menedżera poświadczeń Windows** (Panel sterowania →
Menedżer poświadczeń → Poświadczenia systemu Windows → Poświadczenia ogólne, wpisy „ETL Studio” i
`<połączenie>:<pole>@ETL Studio`). W `connections.json` zostaje tylko znacznik `@credman`. Sekrety są
przypisane do konta Windows, więc serwer (także z autostartu) musi działać na tym samym koncie.
Przy starcie serwer sam przenosi do Menedżera hasła zapisane wcześniej w pliku. Gdy wszystkie połączenia
działają, plik `.etl/.secret.key` nie jest już potrzebny.

Na innych systemach, albo z `ETL_SECRETS=file`, sekrety są szyfrowane kluczem z `ETL_SECRET_KEY` albo
z pliku `.etl/.secret.key` (tworzony automatycznie, chroń go jak hasło). `ETL_SECRETS=vault` wymusza
magazyn systemowy (biblioteka keyring) także poza Windows.

**SQL Server:** domyślny sterownik to ODBC. Obsługuje logowanie Windows (pole „Logowanie Windows”)
i nazwane instancje (host `KOMPUTER\SQLEXPRESS`). Wymaga sterownika „ODBC Driver 17/18 for SQL Server”
([pobierz](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server)).
Sterownik `pymssql` działa bez instalacji, ale tylko z loginem SQL i po TCP (port 1433).

## Silnik

1. Walidacja przed uruchomieniem: typy komponentów, konfiguracja, porty, niepodłączone wejścia, cykle.
2. Kolejność topologiczna.
3. Dane płyną jako `polars.LazyFrame`; wynik każdego portu jest materializowany, co daje
   liczbę wierszy na każdym połączeniu. Błąd komponentu kończy przebieg, kolejne węzły są pomijane.

## Przebiegi w tle

Kolejka to tabela `runs` w bazie metadanych (domyślnie SQLite `.etl/etl.db`, albo PostgreSQL
przez `ETL_DATABASE_URL`). Worker pobiera zadania atomowym `UPDATE`, scheduler co 15 s dodaje
do kolejki przepływy z harmonogramów, których termin minął. Liczba równoległych przebiegów:
`--workers N`.

## Przepływ sterowania (kroki, warunki, pętle)

Drugi rodzaj przepływu, jak Control Flow w SSIS: „Nowy…” → „Przepływ sterowania”. Zamiast
komponentów danych układa się kroki:

| Krok | Co robi |
|---|---|
| Uruchom przepływ | Uruchamia zapisany przepływ (danych albo sterowania); liczbę zapisanych wierszy może zapisać w zmiennej |
| Wykonaj SQL | Wykonuje polecenie; pierwszą wartość wyniku (albo liczbę zmienionych wierszy) zapisuje w zmiennej |
| Pętla „dla każdego” | Uruchamia przepływ dla każdej wartości z listy, wiersza zapytania SQL albo pliku pasującego do wzorca |
| Ustaw zmienną | Wynik wyrażenia, np. `licznik + 1` |
| Wyślij e-mail | Przez połączenie SMTP; temat i treść mogą zawierać `${zmienne}` |
| Operacja na plikach | Kopiuj, przenieś, usuń (wzorce `*.csv`, `**`), utwórz katalog |
| Pauza | Czeka podaną liczbę sekund |

Każdy krok ma wyjścia **OK** (zielone), **Błąd** (czerwone) i **Zawsze** (niebieskie). Krok rusza,
gdy wszystkie prowadzące do niego ścieżki są spełnione; inaczej jest pomijany. Kliknięcie ścieżki
pozwala zmienić jej rodzaj i dodać warunek, np. `wiersze > 0 and status == 'nowy'` (operatory
`== != < > <= >= and or not in`, funkcje `len int float str lower upper abs round min max`).
Przebieg kończy się błędem, jeśli którykolwiek krok się nie udał, także gdy zadziałała ścieżka „Błąd”
(dzięki temu przychodzi powiadomienie).

**Parametry i zmienne.** W panelu po prawej (gdy nic nie jest zaznaczone) definiuje się parametry
przepływu z wartościami domyślnymi. W dowolnym polu konfiguracji, także w przepływie danych, wpisuje się
`${nazwa}`, np. `SELECT * FROM zamowienia WHERE dzien = '${dzien}'` albo `D:\wyniki\${kraj}.csv`.
Uruchamiany przepływ dostaje wszystkie bieżące zmienne. Pętla ustawia `${element}` (nazwa do zmiany),
`${element_nr}`, a dla plików także `${element_nazwa}`; dla zapytania SQL także każdą kolumnę wiersza.
`$${` to dosłowne `${`. Z linii poleceń: `etl-studio run przeplyw.json -p dzien=2026-12-09`.

## Przykład: kursy walut NBP do SQL Server

`examples/nbp/` zawiera gotowy przykład: pobranie tabeli B kursów NBP z zakresu dat (parametry
`data_od`, `data_do`; tabela B wychodzi raz w tygodniu, w środę; zakres najwyżej 93 dni), zapis do
`Exchange.Kursy_walut_stg` (upsert po walucie i dacie) i agregaty MIN/MAX/AVG po kodzie waluty do
`Exchange.Kursy_walut_agg`. Przepływ sterowania `nbp_kursy` najpierw tworzy schemat i tabele (jeśli ich
nie ma), potem uruchamia przepływ danych `nbp_kursy_b`. Wymaga połączenia SQL o nazwie `EXCH`.

## Przykład: import folderu z plikami Excel

`examples/folder/` (skopiuj trzy pliki do `flows\`):

- `folder_excel`: tworzy katalogi archiwum i błędów, potem pętla po `${wejscie}/*.xlsx`.
- `folder_excel_plik`: importuje jeden plik; po sukcesie przenosi go do `${archiwum}`, po błędzie do `${bledy}`
  (z datą i godziną w nazwie). Pętla przechodzi dalej, a na końcu zgłasza, ile plików się nie udało.
- `folder_excel_import`: przepływ danych `Plik Excel (${plik})` → `Tabela SQLite (${baza})` z kolumną `plik`.
  Cel podmień na „Tabela SQL” ze swoim połączeniem.

Parametry domyślne to `D:\ETL\wejscie`, `D:\ETL\archiwum`, `D:\ETL\bledy`. Ustaw harmonogram na
`folder_excel`, np. co 15 minut, a pliki wrzucane do folderu będą wczytywane i odkładane do archiwum.
Jeśli wszystkie pliki mają wejść jednym przebiegiem (bez archiwizacji po jednym), wystarczy wzorzec
w samym źródle „Plik Excel”.

## Podgląd danych w edytorze

- **„👁 Podgląd”** liczy przepływ danych, ale pomija komponenty „cel” (nic nie trafia do SQL ani plików).
  „▶ Uruchom” robi to samo z zapisem.
- Kliknij połączenie, żeby zobaczyć dane (pierwsze 1000 wierszy): wyszukiwanie, sortowanie po kliknięciu
  nagłówka, pobranie widocznych wierszy jako CSV (średnik, UTF-8, otwiera się w Excelu).
- Zakładka **„Profil kolumn”** liczona na wszystkich wierszach: puste (NULL), liczba różnych wartości, min, max.
- Wysokość panelu zmienisz, przeciągając jego górną krawędź.

## Ładowanie cykliczne

- **Zapamiętane zmienne (stan, „watermark”).** Krok „Ustaw zmienną” z opcją „Zapamiętaj na następne przebiegi”
  zapisuje wartość, ale tylko gdy cały przebieg się uda. Następny przebieg zaczyna z tą wartością
  (kolejność: domyślny parametr < zapamiętana wartość < parametr z wywołania). Zapamiętane wartości widać
  i można usunąć w panelu „Przepływ” edytora przepływu sterowania.
- **Daty w wyrażeniach** (tekst RRRR-MM-DD): `today()`, `now()`, `add_days(d, n)`, `days_between(a, b)`,
  `date(x)`, `coalesce(a, b)`. Np. `add_days(ostatnia, 1) if ostatnia else data_start`.
- **Ponawianie:** każdy krok sterowania ma „Ponów po błędzie (razy)” i „Odstęp między próbami (s)”.
- **REST: „404 = brak danych”**: pusty wynik zamiast błędu. Pusty wynik bez kolumn przechodzi przez kolejne
  komponenty jako „brak danych” (cele niczego nie zapisują).
- **Log przebiegu:** w Historii rozwiń przebieg i kliknij „Pokaż log”: kroki, zapytania HTTP, zapisane wiersze,
  ponowienia, pominięcia z powodem. Historia starsza niż 90 dni jest usuwana (`ETL_RUNS_KEEP_DAYS`, 0 = nigdy).

Przykład `examples/nbp/nbp_kursy_codziennie.json`: tworzy tabele, czyta datę ostatniego kursu z
`Exchange.Kursy_walut_stg`, pobiera tylko nowsze tabele (`nbp_kursy_b_stg`, najwyżej 93 dni na raz, 404 = brak
danych, 3 ponowienia co 5 min) i przelicza `Exchange.Kursy_walut_agg` za całą historię. Ustaw mu harmonogram
np. „w dni robocze o 13:00” (tabela B wychodzi w środy).

## Powiadomienia e-mail

1. W panelu „Połączenia” kliknij „+ SMTP” i podaj serwer poczty (np. Gmail: `smtp.gmail.com`,
   port 587, STARTTLS, hasło aplikacji; Outlook/Microsoft 365: `smtp.office365.com`, port 587).
   Przycisk „Testuj” sprawdza logowanie.
2. Na pasku kliknij „Powiadomienia”, zaznacz „Włączone”, wybierz połączenie, wpisz odbiorców
   i kiedy wysyłać (błąd, sukces, tylko przebiegi z harmonogramu). „Wyślij testowy” wysyła próbny mail.

Mail przychodzi po każdym przebiegu w tle (ręcznym „Uruchom w tle” albo z harmonogramu) i zawiera
status oraz liczbę wierszy i czas każdego kroku. Ustawienia: `<katalog przepływów>/.etl/notifications.json`.
Błąd wysyłki nie przerywa pracy serwera, trafia do logu.

## Autostart na Windows

Serwer może startować sam przy logowaniu do Windows, bez okna konsoli. Rejestruje się jako zadanie
„ETL Studio” w Harmonogramie zadań, na Twoim koncie (więc logowanie Windows do SQL Server działa).
Zadanie restartuje serwer co minutę, jeśli ten padnie. W PowerShell, w katalogu projektu:

```powershell
uv run etl-studio-service install --flows D:\ETL\flows
uv run etl-studio-service status
```

Pozostałe polecenia: `start`, `stop`, `uninstall`. Opcja `--port` zmienia port (domyślnie 8765).
`--at-startup` uruchamia serwer już przy starcie systemu, także bez logowania: wymaga PowerShell
uruchomionego jako administrator i pyta o hasło konta Windows. `--print` tylko pokazuje skrypt.

Logi: `<katalog przepływów>\.etl\logs\server.log` (rotowane, 5 plików po 5 MB). Ten sam tryb
z logiem do pliku daje `uv run etl-studio-service run --flows ...` na każdym systemie.
Na Linuksie i macOS do pracy ciągłej użyj Dockera (`docker compose up -d`).
