# Architektura GnomeTree

Punktem wejścia jest `python3 -m gnometree`. Proces aplikacji otwiera jedno lokalne archiwum. Komponenty domenowe korzystają wyłącznie z biblioteki standardowej Pythona. Zależności GTK, Cairo, Poppler i libshumate skupia warstwa prezentacji.

| Moduł | Odpowiedzialność |
| --- | --- |
| `database.py`, pliki SQL | Lokalizacja XDG, blokada procesu, połączenie SQLite, transakcje, migracje |
| `family.py` | Profile, walidacja relacji, współdzielone wydarzenia, wyszukiwanie i budowa linii życia |
| `dates.py` | Typy wartości `Point` i `GeneDate`, precyzja, odmiana nazw miesięcy i sortowanie |
| `tree.py` | Stan centrum i panelu, ograniczenie liczby węzłów, współrzędne kart i zbiór znaczników |
| `media.py`, `backup.py` | Kopiowanie i identyfikacja plików, powiązania, prostokąty oraz przenoszenie archiwum |
| `ui/` | Okno libadwaita, formularze modalne, rysowanie GTK/Cairo i obsługa myszy, widoki biblioteki oraz profili |
| `demo.py` | Generator fikcyjnego drzewa używany przez tryb demonstracyjny i testy |

## Model relacyjny

Schemat początkowy zawiera [schema.sql](../gnometree/schema.sql). Druga migracja dodaje opcjonalną informację o płci, wykorzystywaną m.in. w operacjach dodawania matki, ojca i rodzeństwa. [Migracja 2](../gnometree/002-person-sex.sql)

| Tabela lub widok | Zawartość |
| --- | --- |
| `person` | Imiona i nazwisko, notatki, opcjonalne zdjęcie profilowe, płeć |
| `settings` | Jeden rekord z kluczem obcym do osoby wyróżnionej |
| `relationship` | Skierowana relacja rodzica z dzieckiem lub uporządkowana para jawnie podanego rodzeństwa |
| `event` | Typ, opcjonalna nazwa, odnośnik do miejsca i opis wydarzenia |
| `place` | Nazwa miejsca i opcjonalna para współrzędnych w stopniach dziesiętnych |
| `event_participant` | Para wydarzenie–osoba z rolą osoby głównej, małżonka lub uczestnika |
| `genealogical_date` | Jeden wiersz na wydarzenie, rodzaj daty i wartości obu granic |
| `spouses`, `vitals` | Widoki małżonków oraz narodzin i śmierci danej osoby |
| `media` | Nazwa z importu, rodzaj pliku i unikalny skrót SHA-256 będący nazwą zarządzanej kopii |
| `person_media`, `event_media` | Powiązania wiele do wielu |
| `annotation` | Prostokąt o współrzędnych względnych oraz klucz do przypisania medium–osoba |

Dodanie małżonka tworzy wspólny wpis małżeństwa. Obie osoby w tym wpisie mają rolę małżonka. Pozostałe osoby mogą być zwykłymi uczestnikami. Zmiana wspólnego wpisu jest widoczna u wszystkich uczestników. Ponowny wybór już połączonego małżonka jest idempotentny. MVP modeluje jedno małżeństwo dla danej pary, z możliwością posiadania innych małżonków. Usunięcie osoby usuwa jej uczestnictwa, a wpis pozostaje u pozostałych uczestników. Wydarzenia osierocone po usunięciu osoby są usuwane w tej samej transakcji.

Narodziny dziecka na osi rodzica pochodzą z zapytania łączącego rodzicielstwo z wpisem narodzin dziecka. Każda nowa osoba otrzymuje wpis narodzin o nieznanej dacie. Wpis śmierci pojawia się po zaznaczeniu osoby jako zmarłej albo zarejestrowaniu wydarzenia. Formularz osoby pokazuje opcjonalną datę i miejsce zgonu tylko po zaznaczeniu pola „Osoba zmarła”. Odznaczenie ukrywa pola; ich wartości nie są odczytywane przy zapisie. Istnienie wydarzenia śmierci z rolą osoby głównej potwierdza zgon również przy dacie nieznanej; brak wydarzenia nie potwierdza życia. Nie jest potrzebna osobna flaga ani migracja schematu. Zapis formularza po cofnięciu oznaczenia usuwa prosty wpis śmierci wraz z datą i miejscem; wpis z opisem, dodatkowymi uczestnikami lub powiązanymi mediami wymaga jawnego usunięcia w szczegółach wydarzenia. Role pozwalają przypisać do cudzego wydarzenia narodzin także dodatkowego uczestnika.

Rodzeństwo o znanym wspólnym rodzicu można odnaleźć przez tego rodzica. Użytkownik może również zapisać samo stwierdzenie pokrewieństwa rodzeństwa. Aplikacja nie zakłada wtedy, których rodziców osoby mają wspólnych. Klucze złożone chronią przed duplikatami. Wyzwalacz SQLite korzysta z rekurencyjnego zapytania sprawdzającego, czy nowy rodzic jest już potomkiem dziecka.

## Daty i porządek na osi czasu

Wartości nieznane są zapisane jako SQL `NULL`. Daty znane składają się z roku, opcjonalnego miesiąca i opcjonalnego dnia. Python sprawdza kalendarz gregoriański wraz z latami przestępnymi. Przedział jest błędny, gdy najpóźniejszy możliwy dzień drugiej granicy poprzedza najwcześniejszy możliwy dzień pierwszej. Zapis nie rozstrzyga nakładających się zakresów częściowych.

Sortowanie jest porządkiem prezentacji. Datą odniesienia jest pierwsza granica. Do porównania brakujący miesiąc lub dzień przyjmuje najwcześniejszą możliwą wartość. Przy tej samej wartości kolejność to **przed**, **około**, **dokładna lub częściowa**, **między**, **po**. Ostateczne remisy rozstrzyga identyfikator wpisu. Daty nieznane trafiają na koniec. Przybliżonej dacie aplikacja nie przypisuje arbitralnego marginesu lat. Wyświetlanie zawsze korzysta z pierwotnej precyzji.

## Renderowanie i nawigacja

Baza przechowuje trwały wybór osoby wyróżnionej. Stan `Navigation` przechowuje osobno tymczasowe centrum i otwarty profil. Odczyt profilu lub kliknięcie osoby w panelu nie zmienia centrum. Otwarcie lub zamknięcie panelu wpływa na przestrzeń dostępną dla drzewa.

W drzewie pionowym `select_local_family` wybiera domyślnie do siedmiu kart na rząd i siedmiu pokoleń. Jeśli po jednej stronie centrum brakuje pokoleń, wolne rzędy może wykorzystać druga strona. Najpierw układ rezerwuje miejsca dla przodków, potomków i partnerów osoby w centrum. Następnie przechodzi wszerz po pozostałych powiązaniach. Każda widoczna osoba ma jedno położenie, również przy kilku ścieżkach pokrewieństwa. Wymiary obszaru GTK wpływają na kadrowanie widoku i skalę po użyciu dopasowania.

Układ domyślnie grupuje rodzeństwo dalszych przodków i rozrośnięte boczne gałęzie w pokoleniu rodziców na podstawie wspólnego rodzica. Po uwzględnieniu ręcznie dodanych kart `side_branches` wyznacza gałęzie w obrębie wybranego fragmentu. Chroni centrum, jego partnerów, przodków, potomków i karty potrzebne do zachowania połączeń z nimi. Każdą gałąź przypisuje do jednej ścieżki wychodzącej od chronionych kart, zaczynając od centrum. Zwijanie w centrum ukrywa wszystkie widoczne gałęzie boczne. Przy innej karcie ukrywa tylko dalszą część jej gałęzi. Zwolnionych miejsc nie zajmują nowe osoby. Zmiana centrum zeruje ręczne zwinięcia i rozwinięcia.

Funkcja `layout` układa grupy małżonków, współrodziców i pojedyncze karty od centrum ku dalszym pokoleniom. Bezpośrednie powiązania z poprzednim rzędem wyznaczają preferowane położenia. Karty z powiązaniami pośrednimi korzystają z odstępów między grupami. Jeśli grupy by się nałożyły, układ je rozsuwa, zachowując ich kolejność. Rzadsze rzędy mogą mieć większy odstęp między grupami.

Funkcja `route_corridor` dobiera wysokość poziomych odcinków prowadzących do dzieci i zlicza ich przecięcia z pionowymi odcinkami innych rodzin. Jeśli pozostają przecięcia, `reduce_crossings` próbuje przesuwać całe grupy w obu sąsiednich rzędach i odwracać kolejność kart w grupie. Po każdej próbie przelicza położenia i połączenia w całym widocznym drzewie. Wygrywa mniejsza liczba przecięć, a przy remisie krótsza suma poziomych odcinków w pasach z przecięciami. Przy jednakowym wyniku zostaje dotychczasowa kolejność. Liczba prób jest ograniczona, więc dla złożonych grafów układ może znaleźć tylko lokalne minimum.

Widok GTK otwiera się w skali 1, z kartą osoby w centrum pośrodku obszaru drzewa. Przesuwanie zapisuje punkt środka w układzie współrzędnych drzewa. Powrót do osoby wyróżnionej zeruje przesunięcie, zachowując skalę. Dopasowanie oblicza skalę i środek z granic bieżącego fragmentu drzewa.

Układ grupuje ukryte dzieci według wspólnego rodzica i przypisuje je do przycisku na kartach widocznego rodzeństwa oraz rodzica. Warstwa Cairo rysuje jeden przycisk z trzema kropkami przy górnej krawędzi danej karty. Użytkownik może otworzyć nim zwiniętą gałąź, dodać brakujących członków rodziny do bieżącego widoku lub przejść do innych powiązań. W ostatnim przypadku poprzedni widoczny zbiór pomaga ustalić pierwszeństwo sąsiadów w kolejnym układzie.

## Trwałość zapisu

Wersję schematu wskazuje `PRAGMA user_version`. Przy uruchomieniu wykonywane są kolejne skrypty migracji, każdy w transakcji z aktualizacją numeru wersji. Nowszy, nierozpoznawany format wymaga aktualizacji aplikacji. Kolejną migrację dopisuje się do listy `MIGRATIONS`. Włączone klucze obce odpowiadają m.in. za odpięcie oznaczeń i zdjęcia profilowego podczas usuwania przypisań.

Zagnieżdżone operacje używają punktów zapisu SQLite. Błąd przy tworzeniu osoby wraz z relacją wycofuje cały formularz. Import kopiuje plik do tymczasowej lokalizacji w katalogu mediów, liczy SHA-256 i przenosi gotową kopię pod jej docelową nazwę. Wycofanie importu usuwa nowo utworzony plik. Usunięcie fizycznej kopii medium jest odkładane do zatwierdzenia transakcji.

Kopia korzysta z SQLite Backup API. Archiwum zawiera zarejestrowane pliki wskazane w migawce. Blokada procesu obejmuje zapis, kopię i przywracanie. Przywracanie wypakowuje tylko bazę i oczekiwane pliki o poprawnych nazwach w osobnym katalogu. Sprawdza schemat dla wersji kopii, `integrity_check`, klucze obce, daty i skróty plików, po czym stosuje migracje. Podmiana katalogów następuje po sprawdzeniu. Poprzedni katalog pozwala odzyskać dane, jeżeli proces zakończy się między przemianowaniem starego katalogu i ustawieniem nowego.

W razie nagłego zatrzymania procesu podczas importu lub usuwania na dysku może pozostać niepowiązany plik roboczy. Spójna kopia zapasowa obejmuje pliki zarejestrowane w bazie. Archiwa i kopie są lokalnymi plikami bez szyfrowania aplikacyjnego.

## Dalszy rozwój

Warstwa wymiany GEDCOM może korzystać z tych samych operacji transakcyjnych i walidacji dat. Osobne encje źródeł i cytowań mogą wskazywać współdzielone wydarzenia i media. Zmiany układu, eksport drzewa oraz przyszłe testy przycinania można oprzeć na wyniku `layout` bez zależności od okna GTK.

## Eksperymentalny zapis GTREE v2 (#68)

Moduł `gnometree.container_v2` obsługuje nowe dokumenty, eksport z demo i zapis pod inną nazwą.
`Documents` rozpoznaje nagłówek SQLite, a pozostałe pliki przekazuje czytnikowi ZIP v1.
Przy zapisie v1 w tym samym miejscu okno proponuje migrację. Po potwierdzeniu aplikacja
buduje i weryfikuje tymczasowy dokument v2. Przed podmianą pliku źródłowego sprawdza jego
metadane, kopiuje zapisany plik v1 pod nową nazwę z wyłącznym tworzeniem, synchronizuje
kopię i katalog, zapisuje stan sesji i ponownie sprawdza źródło. Dopiero wtedy wykonuje
`os.replace`. Odmowa migracji zachowuje format v1. Oba czytniki sprawdzają bazę przed przełączeniem kopii roboczej. Czytnik v1 odtwarza wtedy również media.
Kontener SQLite ma `application_id=0x47545245` (GTRE) i `user_version=2`.
Wewnętrzna baza zachowuje własną numerację migracji. Definicje SQL w `SCHEMA`
stanowią wzorzec przy weryfikacji.

- `manifest` zawiera UUID dokumentu, rewizję od 1, czasy UTC utworzenia i zapisu oraz SHA-256 migawki.
- `database_snapshot` mieści jedną migawkę SQLite Backup API. Limit wynosi
  `SQLITE_LIMIT_LENGTH` pomniejszony o 128 bajtów na narzut rekordu.
- `media_objects` przechowuje SHA-256 i długość każdego oryginału lub edytowanej wersji.
  `media_chunks` zawiera bajty bez kompresji w kolejnych częściach od zera po 1 MiB
  (ostatnia może być krótsza). Rozmiar bloku jest roboczy i wymaga pomiarów.

Warstwa dokumentów utrzymuje blokadę i sprawdza metadane pliku. Przy zapisie pod nową
nazwą tworzy i weryfikuje kompletny plik tymczasowy, a następnie publikuje go przez
`os.replace`. Samodzielne wywołanie `save` bez funkcji `before_replace` wymaga wolnej nazwy.
Przy aktualizacji istniejącego dokumentu `save(store, path, expected=token)`
porównuje UUID i rewizję pod blokadą BEGIN IMMEDIATE. Identyczna migawka i zbiór
skrótów kończą zapis bez aktualizacji. Zapis zmienia wyłącznie różnicę zbiorów
mediów, migawkę i manifest w jednej transakcji DELETE/EXTRA. SQLite może ponownie
wykorzystać wolne strony. Po awarii otwarcie do zapisu pozwala SQLite odtworzyć
stan z dziennika. Do tego czasu należy pozostawić plik razem z dziennikiem.

Osobne `verify(path)` czyta całość, sprawdza schemat i spójność kontenera,
skrót migawki, reguły importu v1 (w tym daty), kompletność mediów, kolejność,
rozmiary i skróty. Zwykła aktualizacja zakłada wcześniej sprawdzony dokument.
Przed zatwierdzeniem zapisu sesja zachowuje identyfikator pliku oraz oczekiwany manifest
(UUID, rewizja i skrót migawki). Po przerwaniu procesu pozwala to odróżnić zatwierdzony
zapis od niezapisanej kopii roboczej. Kontrola metadanych zakłada lokalny system plików
i respektowanie blokad. Nie gwarantuje ochrony przed równoległym zapisem przez obcy program
ignorujący blokady. Otwarcie v2 odtwarza migawkę genealogii i sprawdza kompletność indeksu mediów.
Odczyt oryginału sprawdza kolejność bloków, rozmiar i SHA-256 przed publikacją
pliku w katalogu sesji `cache/media`. Importy i edycje pozostają w `archive/media`,
więc usunięcie pamięci podręcznej nie usuwa niezapisanych danych. Jeśli źródło
zmieniło się od otwarcia sesji, aplikacja zgłasza błąd przy próbie pobrania oryginału.
Pełna kontrola `verify(path)` pozostaje dostępna niezależnie od otwierania dokumentu.
Cache oryginałów ma budżet 256 MiB na sesję. Przy odczycie aplikacja usuwa
najdawniej używane kopie. Bieżący plik i pliki używane przez zadania GTK mogą
tymczasowo przekroczyć budżet. Miniatury są odtwarzalne i pozostają poza kontenerem.
Zapis pod nową nazwą odczytuje także media, które jeszcze nie trafiły do cache.


Polecenia `--archive-info`, `--verify-archive` i `--optimize-archive` korzystają
z blokady dokumentu. Optymalizacja zapisuje `VACUUM INTO` w katalogu tymczasowym
obok archiwum, weryfikuje wynik i synchronizuje go przed atomową podmianą.
UUID i numer rewizji pozostają te same. Błąd lub przerwanie przed podmianą
pozostawia poprzedni dokument. Dziennik SQLite wymaga ponownego otwarcia
dokumentu w aplikacji przed uruchomieniem poleceń utrzymania.

## Porównanie dwóch dokumentów

`comparison.read_tree` odtwarza źródło w katalogu tymczasowym przez walidator v1 lub v2
z pełną kontrolą plików mediów. Wątek GTK odczytuje własny stan sesji. Osobny wątek
odczytuje drugi plik i oblicza porównanie. Zamknięcie dialogu zwalnia katalog źródłowy.
Format `.gtree` i schemat bazy pozostają bez zmian.

`Comparison` wyznacza mapy identyfikatorów przed porównaniem wartości. Dla osób i miejsc
korzysta ze wspólnych kluczy wzmianek, jeśli są dostępne. W niezależnych dokumentach
porównuje imiona i nazwiska, także po ślubie, oraz porządkuje kandydatów według dat,
miejsc i rodziny. Kilka wiarygodnych dopasowań wymaga decyzji użytkownika. Media są
rozpoznawane po skrócie SHA-256 oryginału. Wydarzenia porównuje się po typie,
uczestnikach i ich rolach oraz danych wydarzenia. Podmiot urodzenia i zgonu lub para
małżonków pozwalają zestawić różne wersje tego samego wydarzenia. Zmiana dopasowania
osoby przelicza zależne rekordy. Lokalne numery wierszy nie wyznaczają tożsamości.

Porównanie obejmuje oddzielne wpisy dla relacji, przypisań mediów i zestawów oznaczeń
danej osoby na danym medium. Dane obecne tylko lokalnie są prezentowane jako osobna
lista w sekcji częściowej. Bez wspólnej wersji bazowej nie da się ustalić, czy brak
rekordu w źródle oznacza jego usunięcie. Usuwanie wymaga jawnego wyboru.

`merge.Merge` przechowuje decyzje użytkownika poza bazą. Przed zastosowaniem sprawdza
rewizję docelowej sesji. Operacje SQL i instalacja plików korzystają z `Database.atomic`.
Pliki są sprawdzane przed dołączeniem. Wycofanie usuwa nowo zainstalowane obiekty,
a licznik rewizji pomija instrukcje wycofane, które SQLite uwzględnia w `total_changes`.
Zakończenie operacji nie wywołuje zapisu dokumentu.
