# Kontur Native Windows Legacy v1.0.0

Отдельный нативный профиль для Windows 10 и NVIDIA GRID 461.09.

- PaddleOCR-VL-1.6 OCR и searchable PDF;
- Qwen3.5-4B Q5_K_M для PDF summary;
- два режима установки: GPU и SAFE;
- Vulkan с автоматическим CPU fallback для Qwen;
- полностью офлайн, без Docker, WSL и системного Python;
- повторно использует проверенные модели из старого комплекта v2.1.0;
- содержит дополнительный модельный fallback для наборов с пустой `images`;
- четыре Release assets меньше лимита GitHub 2 ГиБ.
- UI hotfix v1.2.1 исправляет обрезание предпросмотра и добавляет прокрутку
  страницы до нижнего края в режиме «По ширине».
- Feature patch v1.3.0 добавляет отдельное саммари PDF/DOCX/XLSX/PPTX/ODT/RTF
  и текстовых документов, экспорт результата OCR в DOCX и LAN-доступ на 8080.
- GPU placement patch v1.3.1 обнаруживает конфликт нумерации CUDA/Vulkan и
  гарантированно размещает OCR и Qwen на разных физических T4.
- Responsive UI patch v1.3.2 исправляет обрезание крупного заголовка на
  главной странице при ограниченной ширине окна.

Проверено на Windows: полный OCR-проход, searchable PDF, summary PDF, Vulkan,
CPU fallback и восстановление моделей из старых Docker-образов с совпадением
SHA-256.
