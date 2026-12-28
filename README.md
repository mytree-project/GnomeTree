# GnomeTree

GnomeTree jest lokalnym archiwum genealogicznym dla Linuksa. Interaktywne drzewo, mapa wydarzeń, kartoteka osób i biblioteka zdjęć oraz dokumentów korzystają z jednej bazy SQLite. Aplikacja używa polskiego interfejsu GTK 4 i libadwaita oraz ustawionego w GNOME jasnego lub ciemnego motywu. Do prowadzenia archiwum wystarcza konto użytkownika na komputerze.

## Uruchomienie

Potrzebne są Python 3.11 lub nowszy, PyGObject, GTK 4, libadwaita **1.5 lub nowsza**, Pycairo z integracją GI, Poppler GLib oraz libshumate 1.x. Odpowiednie wersje tych bibliotek są dostępne m.in. w Ubuntu 24.04 i Debianie 13. Użyj systemowego interpretera Python, który widzi pakiety GI dystrybucji.

Wykonaj poniższe polecenia w katalogu źródeł.

```sh
./scripts/install-deps
/usr/bin/python3 -m gnometree
```

Skrypt instaluje zależności przez APT, DNF lub Pacman (Arch Linux i Manjaro) i korzysta z `sudo`. Instalacja pakietów może wymagać internetu. Archiwum działa lokalnie. Widok mapy pobiera kafelki OpenStreetMap dla oglądanego obszaru i korzysta z pamięci podręcznej. Jeżeli zależności są już zainstalowane, wystarczy drugie polecenie.

Instalacja wpisu menu GNOME i skojarzenia plików `.gtree` dla bieżącego użytkownika jest opcjonalna. Wymaga pakietów `shared-mime-info` i `desktop-file-utils`, które instaluje też skrypt `install-deps`.

```sh
./scripts/install-user
```

Skrypt kopiuje aplikację do `$XDG_DATA_HOME/gnometree-app`, dodaje wpis menu i polecenie `~/.local/bin/gnometree` oraz rejestruje typ MIME i ikonę dokumentu `.gtree`. Domyślna wartość `XDG_DATA_HOME` to `~/.local/share`. Zmienna `BINDIR` pozwala wybrać katalog polecenia.

Po instalacji dwuklik pliku `.gtree` otwiera go w GnomeTree, jeśli system wybrał GnomeTree jako domyślną aplikację dla tego typu. GnomeTree jest też dostępne w menu **Otwórz za pomocą**. Instalator respektuje wcześniejszy wybór domyślnej aplikacji. Polecenie **Zapisz** aktualizuje otwarty plik.

Ponownie uruchom `./scripts/install-user`, żeby zaktualizować kod, ikony i skojarzenie. Polecenie `./scripts/uninstall-user` usuwa instalację i odświeża systemowe rejestry typów plików. Użyj tych samych ustawień `XDG_DATA_HOME` i `BINDIR` co przy instalacji. Pliki `.gtree` i kopie robocze pozostają na dysku.

### Obejrzenie fikcyjnej rodziny

```sh
/usr/bin/python3 -m gnometree --demo
```

Tryb demonstracyjny otwiera osobne tymczasowe archiwum 96 fikcyjnych osób. Zawiera pięć pokoleń przodków Anny Leszczyńskiej, jej małżonka, dzieci i wnuki oraz wydarzenie wspólnej przeprowadzki. Polecenie **Zapisz jako…** pozwala zachować demonstrację z wprowadzonymi zmianami w osobnym pliku `.gtree`.

### Język interfejsu

W menu **☰ → Ustawienia… → Język interfejsu** wybierz **Polski** lub **English**, a następnie uruchom ponownie GnomeTree. W angielskim interfejsie ta sama opcja znajduje się w **Preferences… → Interface language**. Ustawienie dotyczy aplikacji i jest przechowywane poza dokumentami .gtree.

## Pierwsze wpisy

1. W widoku **Drzewo** wybierz **Dodaj pierwszą osobę**. Możesz zacząć od samego nazwiska. Pola są opcjonalne. Profil bez danych osobowych jest identyfikowany numerem.
2. Kliknij **+** pod kartą osoby i wybierz ikonę relacji, np. **Dodaj matkę**. Brak ikony ojca lub matki oznacza, że dany rodzic jest już przypisany. Wpisz dane lub użyj **Wybierz istniejącą osobę**. Zapis osoby i relacji odbywa się w jednej transakcji. Przycisk **Dodaj osobę** w nagłówku tworzy także osoby niepowiązane.
3. Kliknij kartę lewym przyciskiem, aby otworzyć profil po prawej. Ołówek obok imienia i nazwiska otwiera formularz edycji. Kliknięcie awatara otwiera menu zdjęcia profilowego. Możesz wybrać zdjęcie z biblioteki lub z pliku, ustawić kadr albo odłączyć bieżące zdjęcie. **Anuluj** odrzuca zmiany formularza.
4. W zakładce **Osoby** szukaj po imieniu, nazwisku, dacie lub roku urodzenia i śmierci. Wyszukiwarka przyjmuje m.in. `maj 1850`, `1850-05` i `12.05.1850`. Te same kryteria działają w selektorach osób.
5. W profilu wybierz **Dodaj wydarzenie**. Przy wspólnym wydarzeniu dodaj pozostałe osoby w sekcji **Uczestnicy**. Kliknij wpis na linii życia, aby zobaczyć uczestników i dokumenty lub zmienić jego dane.

### Czytanie drzewa

Przodkowie są wyżej, a potomkowie niżej. Prosta linia łączy sąsiadujące karty małżonków. Od jej środka odchodzi wspólna linia do ich dzieci, z osobnym odgałęzieniem do każdego dziecka. Linia przerywana oznacza jawnie zapisane rodzeństwo bez znanego wspólnego rodzica. Ikona domu oznacza osobę wyróżnioną. Aby zmienić ten wybór, otwórz profil innej osoby i kliknij **Ustaw jako osobę wyróżnioną**.

**Centrum** jest pokazane w nagłówku. Drzewo pokazuje do siedmiu pokoleń, wliczając pokolenie centrum. Początkowo w każdym rzędzie mieści się do siedmiu kart, a rozwinięcie rodziny dodaje kolejne. Zmiana rozmiaru okna zmienia obszar widoku. W mniej licznych pokoleniach odstępy między rodzinami rosną, a karty małżonków pozostają blisko siebie.

Przycisk z trzema kropkami w górnej krawędzi karty pokazuje dalsze powiązania. Ukryte rodzeństwo można rozwinąć przy karcie dowolnego widocznego brata lub siostry albo przy karcie wspólnego rodzica. Dodane karty pojawiają się w tym samym widoku. Inne powiązania można przejrzeć, klikając przycisk, aby przenieść centrum do wskazanej osoby.

Kliknij prawym przyciskiem kartę osoby w centrum i wybierz **Zwiń boczne gałęzie**, aby pozostawić na drzewie jej widocznych przodków, potomków i partnerów. Na innych kartach **Zwiń gałąź** ukrywa tylko dalszą część danej gałęzi. Opcja pojawia się, gdy jest co zwinąć. Trzy kropki przywracają ukryte karty. Wybranie **Pokaż na drzewie** dla innej osoby ustawia ją w centrum i resetuje zwinięcia.

Ikona w prawym górnym rogu obszaru drzewa pokazuje bieżący układ. Po kliknięciu otwiera menu z ikonami drzewa pionowego, poziomej klepsydry i obu rozet. Strzałka w górę oznacza rozetę przodków, a strzałka w dół rozetę potomków.

W **poziomej klepsydrze** bezpośredni potomkowie są po lewej, a bezpośredni przodkowie po prawej. Każda kolumna odpowiada jednemu pokoleniu. Początkowo widać do trzech pokoleń po każdej stronie osoby w centrum. Przyciski **+** i **−** przy krawędziach dodają lub ukrywają po jednym pokoleniu po danej stronie.

**Rozeta przodków** pokazuje poziomy podpis osoby centralnej w środku pełnego koła. Linia matki zajmuje górną połowę, gdzie podstawy liter na łukach są skierowane do środka. Linia ojca zajmuje dolną połowę, gdzie podstawy liter na łukach są skierowane na zewnątrz. Od szóstego pokolenia sektory są dłuższe, a imiona, nazwiska i daty biegną wzdłuż promienia z podstawą liter skierowaną w dół ekranu. Przybliż widok, żeby odczytać podpisy w tych pierścieniach.

Każdy sektor dzieli się na dwa sektory rodziców w następnym pierścieniu. Puste sektory oznaczają nieznanych przodków. Początkowo widać trzy pierścienie, a maksymalnie siedem. Przyciski **+** i **−** po prawej dodają i ukrywają pierścienie. Kliknięcie zajętego sektora otwiera profil osoby.

**Rozeta potomków** pokazuje bezpośrednich potomków osoby centralnej ze wszystkich związków. Dzieci zajmują równe części sektora rodzica, uporządkowane według dat urodzenia i nazw. Gdy gałąź się kończy, jej część kolejnych pierścieni pozostaje pusta. Początkowo widać do trzech pokoleń. Przyciski **+** i **−** po lewej zmieniają głębokość o jeden pierścień. Kliknięcie zajętego sektora otwiera profil osoby.

Drzewo pionowe otwiera się w domyślnym rozmiarze kart, więc część gałęzi może wykraczać poza obszar widoku. Przeciągaj tło, aby przesuwać drzewo. Kółko myszy i przyciski lup zmieniają powiększenie. **Dopasuj drzewo** mieści bieżący fragment w oknie. **Powrót do osoby wyróżnionej** przenosi jej kartę na środek przy bieżącym powiększeniu. Przytrzymanie wskaźnika nad kartą pokazuje pełne dane widoczne na karcie. Skróty „ur.” i „zm.” oznaczają urodzenie i śmierć.

Klikanie krewnych na liście w profilu zmienia zawartość panelu. **Pokaż na drzewie** przenosi centrum do oglądanej osoby. Profil pokazuje rodziców, małżonków i dzieci. Gdy wspólny rodzic jest nieznany, można dodać relację rodzeństwa ręcznie.

### Oś życia osób

W menu układów drzewa wybierz **Oś życia osób**. Prostokąty pokazują okres życia na wspólnej osi lat, a rozmycie oznacza niepewną granicę. Pewnie datowane wydarzenia, w tym urodzenia dzieci, wyznaczają ciągły odcinek życia mimo niepewnych dat urodzenia lub śmierci. Przy braku informacji o zgonie pasek zanika na dacie dzisiejszej. Osoby bez dat umożliwiających umieszczenie na osi są w tym widoku pomijane.

Początkowy dobór osób odpowiada drzewu pionowemu i korzysta z jego ustawienia głębokości. **…** obok osoby dodaje do siedmiu dalszych krewnych naraz. Pojedyncze kliknięcie prostokąta otwiera podgląd w pasku bocznym i pokazuje znaczniki dokładnych dat urodzenia i zgonu. Linie do widocznych rodziców i dzieci wypadają w dokładnej dacie urodzenia dziecka. W menu pod prawym przyciskiem polecenie **Pokaż na drzewie** przenosi centrum i zaczyna nowy fragment rodziny. Widok można przesuwać przez przeciąganie, przewijać kółkiem i przybliżać za pomocą **Ctrl** i kółka.

### Wydarzenia i daty

Każdy profil otrzymuje wpis narodzin z początkowo nieznaną datą. Dane o narodzinach i śmierci edytowane w profilu pochodzą z tych samych wydarzeń, które widać na osi czasu. Zaznacz **Osoba zmarła**, aby zapisać informację o śmierci. Dopiero wtedy formularz pokazuje opcjonalne pola daty i miejsca zgonu. Brak wydarzenia śmierci nie oznacza, że osoba żyje. Odznaczenie pola ukrywa datę i miejsce, a zapis cofa oznaczenie wraz z tymi danymi; zdarzenie z dodatkowymi danymi lub powiązaniami usuwa się po potwierdzeniu w szczegółach wydarzenia. Anulowanie formularza pozostawia zapisane dane bez zmian. Narodziny dziecka pojawiają się również u rodziców. Datę i miejsce ślubu można podać już przy dodawaniu małżonka, a później zmienić we wpisie ślubu na osi życia. W profilu każdej osoby można podać także nazwisko używane po ślubie. Dostępne są też chrzest oraz wydarzenia własne z opisem i opcjonalną nazwą.

Linia życia pokazuje datę i miejsce obok kropki. Poniżej widać typ wydarzenia, a w kolejnym wierszu powiązaną osobę, na przykład dziecko lub drugiego małżonka. Własne narodziny i śmierć mają samą nazwę typu. Wydarzenia własne wyświetlają podaną nazwę. Znana data narodzin oraz zapisane wydarzenie śmierci (także bez daty) zamykają linię kropką. Przy nieznanej dacie narodzin lub braku wydarzenia śmierci linia zanika odpowiednio u góry lub u dołu.

Wybierz **Nieznana**, **Dokładna lub częściowa**, **Przed**, **Po**, **Około** lub **Między**. W znanej dacie wymagany jest tylko rok. Przy przedziale każda granica ma własną precyzję. Na przykład „między majem 1850 a 1860” zachowuje miesiąc na pierwszej granicy i sam rok na drugiej. Reguły sortowania opisuje [dokumentacja techniczna](docs/architektura.md).

### Miejsca i mapa wydarzeń

W formularzu osoby, ślubu lub wydarzenia zacznij wpisywać nazwę miejscowości. Wybierz podpowiedź, aby powiązać wydarzenie z zapisanym miejscem. Obok każdej podpowiedzi widać współrzędne, jeśli są znane. Możesz też wpisać samą nazwę. Nazwy ze starszych archiwów są dostępne w podpowiedziach po otwarciu bazy.

Rozwiń **Współrzędne geograficzne**, aby podać szerokość i długość w stopniach dziesiętnych lub w zapisie stopnie, minuty i sekundy, np. `59,43'8" N`. Przycisk **Wybierz na mapie** pozwala wskazać punkt bez wpisywania liczb. Uzupełnienie lub poprawienie współrzędnych wybranego miejsca aktualizuje jego położenie dla wszystkich powiązanych wydarzeń. Miejsca bez współrzędnych pozostają widoczne na linii życia.

W zakładce **Mapa** wybierz **Rodzaje wydarzeń**, aby zmienić filtry. Kliknij pinezkę, aby zobaczyć wydarzenia i akcje przypisane do każdego miejsca. Możesz zmienić położenie miejsca lub usunąć punkt, zachowując nazwę miejsca w archiwum. Liczba na pinezce oznacza grupę wydarzeń. Wybierz wpis z listy, aby zobaczyć jego szczegóły. Imię uczestnika w dymku otwiera jego profil. **Pokaż na drzewie** przenosi do tej osoby w drzewie, a kliknięcie nazwy miejsca w profilu przybliża je na mapie.

Kliknij mapę prawym przyciskiem, wybierz **Dodaj punkt** i wpisz nazwę miejsca. Miejsce bez wydarzeń jest oznaczone szarą pinezką z liczbą 0 i pojawia się w podpowiedziach miejsc w formularzach.

W polu **Szukaj miejsca…** wpisz nazwę lub jej fragment. Podpowiedzi obejmują zapisane miejsca ze współrzędnymi. Wybierz wynik, aby przybliżyć i wyśrodkować mapę. Współrzędne w podpowiedziach pomagają odróżnić miejsca o tej samej nazwie.

### Fotografie i dokumenty

- W zakładce **Media** wybierz **Importuj**. Biblioteka kopiuje pliki JPEG, PNG, GIF, TIFF, BMP, WebP oraz PDF. Dostępność dekoderów obrazów zależy od pakietów systemowych.
- Miniatura dokumentu PDF pokazuje jego pierwszą stronę. Otwórz miniaturę, aby zobaczyć oznaczenia, powiązane osoby i wydarzenia. Kliknij ołówek **Edytuj medium**, aby zmienić nazwę, oznaczenia lub powiązania albo usunąć medium. Drugie kliknięcie ołówka przywraca podgląd. PDF można przeglądać strona po stronie.
- W prawym dolnym rogu podglądu zdjęcia lub PDF użyj ikon **Przybliż**, **Oddal** i **Dopasuj**. Skalę można też zmienić kółkiem myszy z wciśniętym Ctrl. Powiększony obraz lub stronę przeciągnij, aby obejrzeć inny fragment. Podczas oznaczania osoby użyj do przesuwania środkowego przycisku myszy.
- Opcja **Pokaż oznaczenia na zdjęciu** włącza lub ukrywa prostokąty w podglądzie i podczas edycji. Kliknięcie widocznego oznaczenia otwiera profil osoby. W trybie edycji najpierw użyj **Przypisz do osoby**. Następnie wybierz **Zaznacz osobę na zdjęciu**, przeciągnij prostokąt i wybierz jedną z powiązanych osób. Ołówek przy istniejącym oznaczeniu pozwala narysować prostokąt ponownie, a kosz go usuwa.
- Aby przypisać medium do wydarzenia, powiąż je najpierw z co najmniej jednym uczestnikiem tego wydarzenia. Lista wyboru pokazuje wydarzenia, które spełniają ten warunek.
- Po wybraniu zdjęcia profilowego przesuń okrąg i ustaw powiększenie. Kadr zapisuje się po zatwierdzeniu formularza i jest widoczny w profilu oraz na drzewie.
- **Odłącz powiązanie** działa na pojedynczym przypisaniu. Odłączając osobę od zdjęcia, usuwasz również jej oznaczenia na tym zdjęciu i jego ewentualne użycie jako zdjęcia profilowego. Usunięcie samego prostokąta zachowuje przypisanie osoby. **Usuń medium** pokazuje liczbę powiązań i wymaga potwierdzenia.

## Wymiana odkryć między kopiami drzewa

**Utwórz patch…** zapisuje wybrany fragment bieżącego drzewa w osobnym pliku
`.gtree`. Możesz uwzględnić niezapisane zmiany. Patch służy do dodawania danych
i uzupełniania braków. Do przekazania całego drzewa użyj **Zapisz jako…**.

1. W menu wybierz **Utwórz patch…**. Wyszukaj i zaznacz osoby, których pełne profile
   chcesz przekazać. Zaznaczenie pozostaje aktywne po zmianie wyszukiwania.
2. Przejrzyj wymagane wydarzenia i zaznacz dodatkowe wydarzenia oraz media.
   Gwiazdka oznacza pliki powiązane z wybranymi osobami.
3. Zaznacz **kotwice**, czyli osoby potrzebne do połączenia danych z drzewem odbiorcy.
   Jeśli przekazujesz nowo odkrytych rodziców Jana, wybierz rodziców w pierwszym kroku,
   a Jana jako kotwicę. W ten sposób nie przekażesz jego notatek ani pozostałych krewnych.
4. Sprawdź podsumowanie i wybierz **Zapisz jako…**. Plik może ujawnić informacje
   o innych osobach przez notatki, opisy, treść dokumentów oraz oryginały zdjęć sprzed edycji.
   Przed przekazaniem sprawdź także same załączniki.

U odbiorcy otwórz właściwe drzewo, wybierz **Aplikuj patch…** i wskaż otrzymany plik.
Otwarcie patcha z menedżera plików również uruchamia przegląd zmian. Jeśli nie masz
otwartego drzewa, wskaż dokument docelowy.

Sprawdź każdą propozycję. Przy imiennikach wybierz odpowiednią osobę z listy albo użyj lupy.
Różne UUID nie wykluczają dopasowania. Brakującą kotwicę możesz wskazać ręcznie lub pominąć
wraz z zależnymi połączeniami. Dla pełnego profilu możesz również wybrać utworzenie osoby,
jeśli UUID jest wolny. Zdecyduj, które dane i powiązania przyjąć. Konflikty pozostawiają
lokalne wartości. Podobne wydarzenie można dodać osobno po sprawdzeniu danych.

**Zastosuj** wprowadza zatwierdzone zmiany do bieżącej sesji. Zapisz dokument zwykłym
poleceniem **Zapisz**. Anulowanie podglądu nie zmienia drzewa. Ten sam patch można
zastosować ponownie, aby dołączyć wcześniej pominięte dane.

## Udostępnianie rodziny w przeglądarce

W menu wybierz **Eksport → Pobierz ZIP**, potwierdź zakres i wskaż plik z rozszerzeniem `.zip`.
Eksport obejmuje również niezapisane zmiany. Nie zapisuje dokumentu roboczego.
**Przekazuj ZIP tylko zaufanym osobom.** Zawiera całą kartotekę, również dane osób żyjących
i o nieustalonym statusie, nieprzypisane media oraz oryginały sprzed edycji zdjęć.

Rozpakuj cały ZIP i otwórz `index.html` w przeglądarce z włączonym JavaScriptem.
Zachowaj katalog `media/` obok pliku HTML. Wyszukiwanie, profile i oznaczenia działają offline.
W podglądzie PDF widoczne są strony z oznaczeniami. **Otwórz plik** udostępnia pełny dokument.
Do dalszej edycji w GnomeTree zachowaj plik `.gtree`.

## Przechowywanie i przenoszenie danych

Uruchom aplikację bez argumentów, aby zacząć nowy dokument. Istniejące archiwum otworzysz z menu **Otwórz dokument…** albo za pomocą polecenia:

```sh
/usr/bin/python3 -m gnometree ścieżka/do/rodzina.gtree
```

**Ctrl+S** zapisuje bazę i wszystkie powiązane media do bieżącego pliku `.gtree`. Pierwszy zapis nowego dokumentu otwiera okno **Zapisz jako…**. To samo polecenie pozwala zapisać osobną kopię i dalej pracować na niej. Kropka przy nazwie dokumentu oznacza zmiany czekające na zapis. Przed zamknięciem takiego dokumentu możesz zapisać zmiany, odrzucić je lub anulować zamknięcie.

Przy otwieraniu GTREE v2 aplikacja sprawdza migawkę genealogii i indeks mediów. Oryginały pobiera do pamięci podręcznej sesji w miarę użycia i wtedy sprawdza ich SHA-256. Pełną kontrolę kontenera można uruchomić poleceniem podanym w sekcji testów. Dokument ZIP v1 przechodzi pełne sprawdzanie przy otwieraniu. GnomeTree blokuje równoczesną edycję tego samego pliku w tym samym profilu danych. Jeśli plik zostanie zmieniony z zewnątrz, użyj **Zapisz jako…**, aby zachować swoją wersję pod inną nazwą.

Po awarii GnomeTree automatycznie proponuje odzyskanie niezapisanych zmian przy otwieraniu danego pliku. Przy uruchomieniu bez wskazanego pliku pyta kolejno o wszystkie odnalezione kopie robocze ze zmianami, także o dokumenty bez nazwy. **Odzyskaj i zapisz** aktualizuje plik `.gtree` po potwierdzeniu. Jeśli plik zmienił się poza GnomeTree, odzyskane dane można zachować przez **Zapisz jako…**. **Odrzuć zmiany** otwiera ostatnią zapisaną wersję, a **Później** zachowuje kopię roboczą na kolejne otwarcie. Odzyskany dokument bez nazwy można zapisać po wyborze pliku docelowego.

Kopie robocze, ścieżka źródłowa i zapisany stan odniesienia znajdują się w `$XDG_DATA_HOME/gnometree-documents/sessions/`. Nowe dokumenty `.gtree` używają [GTREE v2](docs/architektura.md#eksperymentalny-zapis-gtree-v2-68). Kontener SQLite zawiera migawkę bazy genealogicznej i oryginalne bajty mediów. Przy zmianie danych osoby aplikacja aktualizuje migawkę, pozostawiając zapisane media bez zmian. Po awarii pozostaw plik dziennika `-journal` obok dokumentu do czasu ponownego otwarcia w GnomeTree.

**Starsze dokumenty ZIP v1.** Przy zapisie do tego samego pliku GnomeTree zapyta o przejście na v2. Starsze wersje aplikacji nie otworzą v2.

- **Utwórz kopię i przejdź na v2** zachowuje ostatnią zapisaną wersję v1 obok oryginału, np. jako `Rodzina-v1.gtree`. Jeśli nazwa jest zajęta, aplikacja dodaje numer. Bieżące zmiany trafią do `Rodzina.gtree` w formacie v2. Potrzebne jest miejsce na nowy dokument i kopię v1.
- **Zapisz w v1** zapisuje bieżące zmiany w dotychczasowym formacie. Przy kolejnym zapisie aplikacja ponownie zaproponuje migrację.
- **Anuluj** pozostawia dokument otwarty z niezapisanymi zmianami.

Możesz też wybrać **Zapisz jako…** i podać nową nazwę, aby utworzyć dokument v2 i pozostawić oryginał v1 pod dotychczasową nazwą.

## Utrzymanie archiwum GTREE v2

Zamknij dokument przed uruchomieniem poleceń. Wyniki są podawane w JSON, a rozmiary w bajtach.

```sh
/usr/bin/python3 -m gnometree --archive-info Rodzina.gtree
/usr/bin/python3 -m gnometree --verify-archive Rodzina.gtree
/usr/bin/python3 -m gnometree --optimize-archive Rodzina.gtree
```

Po usunięciu medium SQLite może wykorzystać zwolnione strony przy kolejnym zapisie. Rozmiar pliku może wtedy pozostać bez zmian. Optymalizacja odzyskuje miejsce, tworząc tymczasowy plik obok dokumentu. Zapewnij wolne miejsce co najmniej równe rozmiarowi archiwum i zapas na operacje SQLite. Usuwanie mediów i optymalizacja nie zapewniają bezpiecznego wymazania danych z nośnika.

## Testy

### Jak sprawdzić GTREE v2

1. Uruchom `/usr/bin/python3 -m gnometree --demo`. Wybierz **Zapisz jako…** i zapisz fikcyjną rodzinę jako `Rodzina-v2.gtree`.
2. Zamknij demo. Otwórz plik w zwykłym trybie GnomeTree. Dodaj zdjęcie i naciśnij **Ctrl+S**.
3. Zmień imię, zapisz i otwórz plik ponownie. Sprawdź imię i zdjęcie. Kolejną zmianę odrzuć przy zamykaniu i sprawdź, czy zachowała się zapisana wersja.
4. Opcjonalnie w katalogu źródeł sprawdź integralność pliku i odczytaj jego UUID oraz numer rewizji, podając właściwą ścieżkę.

```sh
/usr/bin/python3 -c 'from gnometree.container_v2 import verify; import sys; print(verify(sys.argv[1]))' Rodzina-v2.gtree
```

### Testy automatyczne

Testy logiki i zapisu danych uruchamia moduł `unittest`.

```sh
/usr/bin/python3 -m unittest -v tests.test_archive
```

W sesji graficznej można sprawdzić również natywne okna i formularze.

```sh
/usr/bin/python3 -m unittest discover -v
```

Na maszynie bez monitora można użyć `xvfb`, `xauth` i `dbus-run-session`.

```sh
GTK_A11Y=none GSK_RENDERER=cairo xvfb-run -a dbus-run-session -- /usr/bin/python3 -m unittest discover -v
```

Testy korzystają z katalogów tymczasowych. Bez wymaganych bibliotek graficznych lub wyświetlacza moduł testów GTK zgłasza pominięcie.

## Tłumaczenia

Polskie komunikaty są kluczami przekazywanymi do `tr()` w kodzie. Angielski katalog znajduje się w `gnometree/locales/en.json` i jest odczytywany przez Pythona razem z pakietem aplikacji. Aby dodać język, dopisz go do `LANGUAGES` w `gnometree/i18n.py`, dodaj katalog JSON i regułę liczby mnogiej. Zachowuj nazwy parametrów, takich jak `{count}`, w tłumaczonych komunikatach. Nazwy osób, miejsc, tytuły własne i notatki pochodzą z archiwum.

## Zakres MVP

Widok drzewa skupia się na lokalnym fragmencie rodziny i przy dużych powiązaniach może rysować przecinające się linie. Tekst dłuższy od karty jest skracany na karcie. Pełne dane są dostępne w podpowiedzi i profilu. Import oraz otwieranie i zapisywanie dokumentów działają synchronicznie, więc duże pliki mogą chwilowo zatrzymać odświeżanie okna. Miniatury w bibliotece Media powstają w tle. Obsługiwane są daty od roku 1 do 9999 i pliki PDF dostępne bez hasła.

Do ręcznego sprawdzenia na komputerze docelowym pozostają integracja z menu i selektorem plików GNOME, działanie pod Waylandem przy skalowaniu ułamkowym oraz wydajność na własnej kolekcji skanów. Kierunki dalszego rozwoju obejmują wymianę GEDCOM, źródła i cytowania, eksport drzewa oraz usprawnianie układu rozbudowanych rodzin.

[Architektura i model danych](docs/architektura.md) · [Licencja MIT](LICENSE)
