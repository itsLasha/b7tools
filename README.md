# b7tools

Две маленькие программы для Windows 10/11, которые живут в трее и почти не тратят ресурсы.

| | Что делает | Скачать |
|---|---|---|
| **b7tracker** | Показывает заряд беспроводных наушников, мышек, клавиатур и геймпадов: оверлей поверх экрана в стиле iOS и подсказка в трее с оставшимся временем работы | [b7tracker.exe](https://github.com/itsLasha/b7tools/releases/latest/download/b7tracker.exe) |
| **b7tube** | Видео с YouTube поверх всех окон: настраиваемая прозрачность и размер, скрытие и показ по хоткею | [b7tube.zip](https://github.com/itsLasha/b7tools/releases/latest/download/b7tube.zip) |

---

## b7tracker

Находит устройства сам и показывает их заряд кольцами, как виджет «Батареи» на iPhone. При наведении на иконку в трее видно:

```
AirPods Max - 70% ~14ч
X11SE Mouse - 87% ~2ч 15м
```

Оставшееся время программа вычисляет сама: замеряет, как быстро садится батарея, и запоминает это. Первые часы вместо времени будет написано «считаю…».

**Что поддерживается**

- Любые Bluetooth-устройства, заряд которых видит Windows
- AirPods и Beats, включая статус зарядки и кейс
- Logitech: Unifying, Bolt, Lightspeed и гарнитуры G
- Razer: беспроводные мыши и клавиатуры
- Гарнитуры HyperX (Cloud Alpha / Cloud II / Cloud Flight Wireless), SteelSeries (Arctis, Arctis Nova), Corsair (Void, HS, Virtuoso)
- Любые HID-устройства, которые сообщают заряд по стандарту
- Мышь X11SE с 2.4G-приёмником

Устройства с закрытым протоколом (часть китайских 2.4G-мышек и клавиатур) не определятся. Создай issue, если хочешь, чтобы твоё устройство добавили.

**Установка**

1. Скачай [b7tracker.exe](https://github.com/itsLasha/b7tools/releases/latest/download/b7tracker.exe) и запусти. Устанавливать ничего не нужно.
2. В меню иконки в трее:
   - **Положение**: угол экрана, «Переместить мышкой», «Закрепить на месте»
   - **Устройства**: какие показывать
   - **Запускать вместе с Windows**

---

## b7tube

Видео продолжает играть в самом браузере: твой аккаунт, без второй загрузки. b7tube лишь управляет окном «Картинка в картинке»: делает его прозрачным, держит поверх всех окон, прячет и показывает по хоткею.

**Установка**

1. Скачай [b7tube.zip](https://github.com/itsLasha/b7tools/releases/latest/download/b7tube.zip) и распакуй в постоянную папку.
2. Запусти `b7tube.exe`: в трее появится иконка.
3. Расширение для Chrome (по желанию, для открытия по Alt+P):
   - открой `chrome://extensions` и включи **«Режим разработчика»**;
   - нажми **«Загрузить распакованное»** и выбери папку `b7tube-extension`.
4. Открой видео на YouTube и нажми **Alt+P**. Без расширения: два раза правой кнопкой по видео → **«Картинка в картинке»**.

**Клавиши**

| Клавиши | Действие |
|---|---|
| `Ctrl + ↑` | скрыть / показать |
| `Ctrl + Alt + ↑ / ↓` | прозрачность |
| `Ctrl + Alt + = / -` | размер (или тяни окно мышкой за край) |
| `Ctrl + Alt + T` | сквозные клики: окно видно, но не мешает кликать |

Хоткеи можно поменять в `%APPDATA%\b7tube\settings.json`. Для игр включай режим «оконный без рамки»: в полноэкранном режиме окно видно не будет.

---

## Если Windows не даёт запустить

Программы не подписаны цифровой подписью.

- **SmartScreen** («Система Windows защитила ваш компьютер»): нажми **«Подробнее» → «Выполнить в любом случае»**.
- **Нет кнопки запуска**: правой кнопкой по exe → «Свойства» → поставь галочку **«Разблокировать»**. Если не помогло, файл блокирует «Интеллектуальное управление приложениями» (Smart App Control) в «Безопасности Windows». Его можно отключить, но на многих системах потом нельзя включить обратно.

## Сборка из исходников

Нужен Python 3.12.

```bash
pip install pystray pillow hidapi pyinstaller winrt-runtime winrt-Windows.Devices.Bluetooth winrt-Windows.Devices.Bluetooth.Advertisement winrt-Windows.Devices.Enumeration winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams
python b7tracker/tools/build.py
python b7tube/tools/build.py
```

Готовые файлы появятся в `b7tracker/release` и `b7tube/release`.

## Благодарности

Протоколы устройств взяты из открытых проектов [HeadsetControl](https://github.com/Sapd/HeadsetControl), [OpenRazer](https://github.com/openrazer/openrazer), [Solaar](https://github.com/pwr-Solaar/Solaar) и [AirPodsDesktop](https://github.com/SpriteOvO/AirPodsDesktop).

## Лицензия

[MIT](LICENSE): можно свободно использовать, менять и распространять.
