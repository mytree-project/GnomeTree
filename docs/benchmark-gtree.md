# Benchmark GTREE v1 i v2

Uruchom w katalogu repozytorium na linuksowym woluminie z miejscem na kopię roboczą, dokument, dodatkową kopię po otwarciu oraz plik tymczasowy. Zaplanuj ponad czterokrotność rozmiaru wejścia. Każdy wariant korzysta z osobnego katalogu tymczasowego usuwanego po pomiarze.

```sh
PYTHONPATH=. /usr/bin/python3 scripts/benchmark-gtree.py --directory /ścieżka/do/woluminu --size-mib 1024
```

Dane są deterministyczne. Pliki po 64 MiB mają nagłówek PDF i prawie niekompresowalną zawartość. Benchmark mierzy pierwszy zapis, zapis po zmianie danych osoby, zapis po imporcie dodatkowych 16 MiB, zapis po usunięciu jednego obiektu, zweryfikowane otwarcie oraz zapis pełnej kopii. Edycja, import do sesji i usunięcie z sesji odbywają się przed pomiarem zapisu.

Każda operacja działa w nowym procesie. Wynik JSONL obejmuje czas, rozmiar dokumentu, szczytowy RSS procesu oraz liczniki `/proc/PID/io`. Liczniki `rchar` i `wchar` uwzględniają operacje obsłużone z cache. `read_bytes` i `write_bytes` zależą od systemu plików i cache systemowego.

`extra_disk_bytes` podaje największy zaobserwowany spadek wolnego miejsca względem startu. `sampled_temporary_bytes` szacuje nadwyżkę ponad zajętość przed operacją i po niej. Wolne miejsce jest próbkowane co 10 ms na całym woluminie. Te pomiary mogą pominąć krótkie skoki i uwzględnić aktywność innych procesów. Cache systemowy pozostaje rozgrzany. Wariant ZIP bez kompresji korzysta z tej samej implementacji v1 z ustawieniem `ZIP_STORED`.

## Pomiar bazowy dla 1 GiB mediów
Wyniki otwarcia v2 poniżej pochodzą z wersji, która przy otwarciu odtwarzała wszystkie media. Aktualny skrypt v2 mierzy otwarcie migawki z odroczonym odczytem mediów.

Jeden przebieg na Linux x86-64, Python 3.13.5, SQLite 3.46.1 i woluminie overlay. Wszystkie kolumny rozmiaru podano w MiB. Kolumny odczytu i zapisu pochodzą z liczników fizycznych procesu.

| Format | Operacja | Czas (s) | RSS | Odczyt | Zapis | Dodatkowe miejsce | Tymczasowe | Plik |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| zip-deflated | create | 30.064 | 26.06 | 0.00 | 1024.46 | 1024.62 | 0.11 | 1024.32 |
| zip-deflated | metadata | 28.602 | 26.06 | 0.00 | 1024.48 | 1024.64 | 1024.23 | 1024.32 |
| zip-deflated | add | 27.875 | 26.06 | 0.38 | 1040.44 | 1055.84 | 1024.42 | 1040.32 |
| zip-deflated | remove | 27.267 | 26.06 | 0.00 | 1024.43 | 1008.46 | 1008.46 | 1024.32 |
| zip-deflated | open | 2.286 | 26.06 | 0.00 | 1024.14 | 1024.21 | 0.11 | 1024.32 |
| zip-deflated | copy | 29.807 | 26.06 | 0.12 | 1024.43 | 1024.41 | 0.10 | 1024.32 |
| zip-stored | create | 1.787 | 26.08 | 0.00 | 1024.21 | 1024.21 | 0.10 | 1024.10 |
| zip-stored | metadata | 1.439 | 26.08 | 0.00 | 1024.20 | 1024.19 | 1024.19 | 1024.10 |
| zip-stored | add | 1.425 | 26.08 | 0.00 | 1040.20 | 1056.20 | 1024.20 | 1040.10 |
| zip-stored | remove | 1.590 | 26.08 | 0.00 | 1024.20 | 1016.20 | 1016.20 | 1024.10 |
| zip-stored | open | 2.000 | 26.08 | 0.00 | 1024.10 | 1024.20 | 0.11 | 1024.10 |
| zip-stored | copy | 3.001 | 26.08 | 0.00 | 1024.20 | 1024.20 | 0.10 | 1024.10 |
| sqlite | create | 3.487 | 28.15 | 0.00 | 1025.76 | 1025.73 | 0.19 | 1025.54 |
| sqlite | metadata | 0.009 | 26.08 | 0.00 | 0.41 | 0.09 | 0.00 | 1025.64 |
| sqlite | add | 0.055 | 28.18 | 0.00 | 16.51 | 32.26 | 0.25 | 1041.66 |
| sqlite | remove | 0.072 | 26.08 | 0.00 | 32.54 | 0.30 | 0.30 | 1041.66 |
| sqlite | open | 1.945 | 27.19 | 0.00 | 1024.10 | 1024.21 | 0.11 | 1041.66 |
| sqlite | copy | 3.457 | 28.14 | 0.00 | 1025.77 | 1025.72 | 0.18 | 1025.54 |

Na tym zestawie proponowany próg regresji dla zapisu po zmianie osoby to mniej niż 1% rozmiaru biblioteki w liczniku zapisanych bajtów procesu. Pomiar 10, 50 i 100 GiB wymaga większego woluminu. Na użytym woluminie dostępne było 7,4 GiB przed uruchomieniem.

## Kontrola regresji zapisu metadanych

```sh
PYTHONPATH=. /usr/bin/python3 scripts/benchmark-gtree.py --directory /ścieżka/do/woluminu --size-mib 1024 --check-incremental
```

Ten tryb wykonuje pierwszy zapis v2 oraz aktualizację po dodaniu osoby. Zwraca kod błędu, jeżeli zapis aktualizacji osiągnie 1% rozmiaru wejściowej biblioteki mediów. Próg dotyczy syntetycznej biblioteki z tego skryptu. Kontrola używa licznika logicznego `wchar`, dzięki czemu obejmuje zapisy przyjęte przez cache systemowy. Czas pozostaje pomiarem informacyjnym.

W kontrolnym przebiegu zapis po dodaniu osoby wyniósł 419 056 bajtów logicznych dla każdego z trzech rozmiarów biblioteki — 128 MiB, 1 GiB i 2 GiB. Próg 1% został spełniony we wszystkich trzech próbach.
