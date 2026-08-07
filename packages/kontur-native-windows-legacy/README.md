# Kontur Native OCR + PDF Summary for legacy GRID

Нативное офлайн-дополнение к набору
`kontur-paddle-summary-dual-vgpu-windows10-offline-kit-v2.1.0`.

Целевая система:

- Windows 10 x64 21H1/21H2;
- две NVIDIA GRID T4-16Q;
- гостевой GRID-драйвер 461.09;
- закрытый контур без доступа в интернет.

Docker и WSL не используются. PaddleOCR-VL-1.6 работает через переносимый
Python/PyTorch runtime, а Qwen3.5-4B Q5_K_M — через нативный llama.cpp Vulkan
с автоматическим CPU fallback.

## Установка готового Release

1. Скачайте все файлы Release, включая четыре файла
   `native-runtime-lite.tar.part-*`.
2. Положите их в корень старого офлайн-набора v2.1.0. Папку `images` и её
   содержимое не удаляйте.
3. Запустите `NATIVE-INSTALL-GPU.cmd`.
4. Если настоящий CUDA-тест не пройдёт на драйвере 461.09, запустите
   `NATIVE-INSTALL-SAFE.cmd`.
5. Откройте `http://127.0.0.1:8080`.

Установщик автоматически объединяет части runtime, проверяет SHA-256 и
извлекает модели из старых Docker-образов. Сами модели в новом Release не
дублируются.

Если старые Docker-образы отсутствуют или папка `images` пуста, скачайте также
три файла `native-models.tar.part-*`, `NATIVE-MODELS.SHA256` и обновлённый
`install-native.ps1`. Установщик автоматически использует этот резервный пакет.

Подробная инструкция находится в `NATIVE-README.txt`.

## UI hotfix v1.2.1

Для уже установленной версии скачайте `INSTALL-UI-HOTFIX.cmd`,
`INSTALL-UI-HOTFIX.ps1`, `web-ui-hotfix-v1.2.1.zip` и `UI-HOTFIX.SHA256` в
одну папку, затем запустите CMD-файл. OCR-службы не перезапускаются.

Исправлено обрезание длинной страницы. Режим «Вписать» показывает страницу
целиком, а «По ширине» даёт настоящую внутреннюю прокрутку до нижнего края PDF
с постоянно видимой полосой прокрутки. Улучшена раскладка для окон 1024–1280 px.

## Feature patch v1.3.0

Для уже установленной версии скачайте `INSTALL-FEATURE-PATCH.cmd`,
`INSTALL-FEATURE-PATCH.ps1`, `kontur-feature-patch-v1.3.0.zip` и
`FEATURE-PATCH.SHA256` в одну папку, затем запустите CMD-файл от администратора.
Службы будут автоматически перезапущены; повторно устанавливать runtime и
модели не нужно.

Патч добавляет:

- отдельный режим саммари без OCR для PDF с текстовым слоем, DOCX, XLSX, PPTX,
  ODT, RTF, TXT, Markdown, CSV/TSV, JSON, XML/HTML, LOG и EML;
- скачивание DOCX после OCR, включая уже обработанные задания;
- прямой доступ к веб-интерфейсу по IP виртуальной машины на TCP 8080;
- правило Windows Firewall только для локальной подсети.

Старые бинарные форматы DOC, XLS и PPT необходимо предварительно сохранить в
современном формате DOCX, XLSX или PPTX.

## GPU placement patch v1.3.1

Для систем, где CUDA `gpu:0` и Vulkan `Vulkan1` указывают на одну физическую
GRID T4, скачайте `INSTALL-GPU-PLACEMENT-PATCH.cmd`,
`INSTALL-GPU-PLACEMENT-PATCH.ps1`, `kontur-gpu-placement-patch-v1.3.1.zip` и
`GPU-PLACEMENT-PATCH.SHA256` в одну папку и запустите CMD-файл.

Supervisor измеряет память каждой физической GPU до и после загрузки Qwen и
запускает PaddleOCR на другой карте через `CUDA_VISIBLE_DEVICES`. После старта
установщик проверяет, что OCR и Summary получили разные физические номера GPU.
Веб-интерфейс и health API показывают фактическое размещение.

## Responsive UI patch v1.3.2

Если крупный заголовок на главной странице заходит под карточку загрузки,
скачайте `INSTALL-RESPONSIVE-UI-PATCH.cmd`,
`INSTALL-RESPONSIVE-UI-PATCH.ps1`, `responsive-ui-patch-v1.3.2.zip` и
`RESPONSIVE-UI-PATCH.SHA256` в одну папку и запустите CMD-файл.

Патч исправляет размер и перенос заголовка на разрешениях от 1024 до 1920 px.
Службы OCR и Summary не перезапускаются.

## Состав профилей

- `GPU`: OCR и Qwen автоматически разводятся по двум разным T4.
- `SAFE`: OCR на CPU; Qwen через Vulkan с автоматическим переходом на CPU.

## Размер

- исходники и установщики: меньше 300 КБ;
- runtime без моделей: 6 384 537 600 байт (5,95 ГиБ);
- Release: четыре части меньше 2 ГиБ каждая.

## Проверка

- SHA-256 объединённого runtime:
  `2560ee76d34787026808c2d9444d5886b939ab98cb68b3d71e1475db045816de`;
- хеши отдельных частей: `NATIVE-LITE-PARTS.SHA256`;
- установщик также проверяет исходные Docker-образы и три извлечённые модели.

GRID-лицензия должна быть активирована штатно. Этот пакет не изменяет и не
обходит лицензирование NVIDIA.
