ad_detect.py — определяет видео YouTube-канала, содержащие рекламные блоки,
используя API проекта SponsorBlock.

Скрипт принимает идентификатор канала (UC...) или его URL, получает список
видео канала и проверяет каждое видео через SponsorBlock API
(https://sponsor.ajay.app). Результат сохраняется в файл «<Название канала>.md»
в виде списка URL видео, содержащих рекламные сегменты.

Примеры:
```bash
    python3 ad_detect.py UCxxxxxxxxxxxxxxxxxxxxxx
    python3 ad_detect.py https://www.youtube.com/@YourChannel --videos 3
    python3 ad_detect.py https://www.youtube.com/@YourChannel --videos all
```

## Сборка standalone-исполняемого файла

Скрипт использует только стандартную библиотеку Python, поэтому легко упаковывается в единый исполняемый файл (PyInstaller):

```bash
pip install pyinstaller
python -m PyInstaller --onefile --name ad_detect --strip ad_detect.py
```

Исполняемый файл появится в `dist/ad_detect` (для текущей ОС: Linux/macOS/Windows).

Автопостроение: при пуше тега вида `v*` GitHub Actions (`build-release.yml`) собирает
бинарники для Linux (x86_64), Windows (x86_64) и macOS (arm64) и публикует их
в GitHub Release:

```bash
git tag v0.1.0 && git push origin v0.1.0
```