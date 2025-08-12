
# Telegram TradingView Signal Bot

## Что нужно
- TELEGRAM_TOKEN — токен бота (BotFather)
- CHAT_ID — id чата (или твой Telegram id)
- PROB_THRESHOLD — порог вероятности (по умолчанию 90)
- POLL_INTERVAL — интервал проверки в секундах (по умолчанию 300)

## Запуск на Railway
1. Создать репозиторий и залить эти файлы.
2. В Railway -> New Project -> Deploy from GitHub -> выбрать репозиторий.
3. В Settings -> Variables добавить TELEGRAM_TOKEN и CHAT_ID.
4. Deploy — Bot запустится и будет работать 24/7.
