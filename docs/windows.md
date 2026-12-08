# Windows (x86-64)

Pierwszy cel portacji: Windows 11 x86-64, z tym samym GTK 4 i libadwaita co na GNOME. Wydanie testowe wymaga weryfikacji na czystym Windows. Archiwum pozostaje w %LOCALAPPDATA%\gnometree; instalator używa osobnego katalogu %LOCALAPPDATA%\Programs\GnomeTree. Odinstalowanie nie usuwa archiwum. Kopie .gtree można przenosić między systemami przy zgodnych wersjach schematu.

## CI

Workflow Linux and Windows uruchamia testy archiwum i GUI na obu platformach. Na Windows używa MSYS2 UCRT64 i przygotowuje instalator Inno Setup. Po udanym przebiegu pobierz artefakt GnomeTree-Windows-x86_64 z zakładki Actions (nie publikuje automatycznie wydania). Instalator jest niepodpisany; Windows może pokazać ostrzeżenie SmartScreen. Przed publiczną dystrybucją sprawdź licencje i zapewnij dostęp do odpowiadających wersjom źródeł bibliotek (manifest runtime-packages.txt w pakiecie).

## Linux

Rozwijaj aplikację tak jak dotąd:

```sh
./scripts/install-deps
/usr/bin/python3 -m unittest -v tests.test_archive tests.test_tree_connections tests.test_platform
/usr/bin/python3 -m gnometree --demo
```

Z Linuksa możesz pobrać gotowy instalator z CI. Lokalny build Windows wymaga obecnie maszyny wirtualnej Windows (np. QEMU/KVM) lub hosta Windows. Bezpośredni cross-build z Linux/Wine nie jest zaimplementowany ani wspierany.

## Lokalny build Windows

Zainstaluj MSYS2 (https://www.msys2.org/) i Inno Setup 6 (https://jrsoftware.org/isinfo.php). W terminalu MSYS2 UCRT64 zaktualizuj system: `pacman -Syu` (jeśli poprosi o restart terminala, wykonaj go i powtórz). W katalogu repozytorium wykonaj:

```sh
bash packaging/windows/install-deps.sh
python -m unittest -v tests.test_archive tests.test_tree_connections tests.test_platform
python -m unittest -v tests.test_desktop
python -m gnometree --demo
bash packaging/windows/build.sh
```

Przetestuj przenośny katalog dist/GnomeTree: uruchom GnomeTree.cmd lub w zwykłym PowerShell:

```powershell
.\dist\GnomeTree\bin\python.exe -I .\dist\GnomeTree\launcher.pyw --smoke-test
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" packaging/windows/installer.iss
```

Rezultat: dist/GnomeTree-Setup-x86_64.exe. Sprawdź instalację, tryb demo, zapis/odczyt danych, zdjęcia, PDF, mapy (HTTPS), skalowanie DPI, motyw oraz backup i restore na czystej maszynie bez MSYS2. Przywracanie archiwum podczas blokady plików przez inny program może zakończyć się błędem; nie usuwaj ręcznie katalogu .restore-old. Podgląd PDF na Windows używa pamięci zamiast utrzymywać otwarty uchwyt do pliku. Nie przechowuj aktywnego archiwum na współdzielonym dysku sieciowym.

Pakiet jest celowo szeroki (kopiuje runtime z czystego UCRT64); optymalizacja rozmiaru, podpisywanie i automatyczna publikacja Releases to osobne zadania.

Test wyboru zdjęcia automatyzuje odpowiedzi asynchronicznego Gtk.FileDialog (anulowanie, zamknięcie i wybór pliku), a nie kontrolki natywnego okna systemowego. Przed wydaniem ręcznie sprawdź otwieranie okna wyboru pliku, anulowanie, wybór zdjęcia oraz zapis i przywracanie kopii na Windows i GNOME.
