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