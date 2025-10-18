import logging
import pandas as pd
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ConversationHandler, ContextTypes
)
from io import BytesIO
from datetime import datetime, timedelta
# Импорт для использования HTML разметки
from telegram.constants import ParseMode 
# Убедитесь, что make_readable не объявлена как async, иначе нужно убрать await в generate_report
from parse import get_report_rassmotreno_go, get_report_ostatok, get_report_perenapravleno, make_readable

# ВАЖНО: Замените на ваш тоken!
BOT_TOKEN = 


# Настройка логирования в файл и консоль
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[
        logging.FileHandler("app.log", mode="a", encoding="utf-8"),  # запись в файл
        logging.StreamHandler()  # вывод в консоль
    ]
)

logger = logging.getLogger(__name__)
# Убираем спам от httpx и telegram
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("telegram.ext").setLevel(logging.WARNING)



# --- Состояния для ConversationHandler ---
REPORT_SELECTION, DATE_RANGE_CHOICE, DATE_FROM, DATE_TO, DECISION_SELECTION = range(5) 

# --- Обработчики команд и состояний ---

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Начало диалога и выбор отчета."""
    # Получаем объект для отправки сообщения (message или callback_query.message)
    user = update.effective_user  # объект пользователя
    username = user.username      # @ник
    first_name = user.first_name  # имя
    last_name = user.last_name    # фамилия (может быть None)
    logger.info(f"Пользователь запустил бота: {first_name} {last_name} (@{username})")
    if update.message:
        message_object = update.message
    elif update.callback_query:
        message_object = update.callback_query.message
    else:
        # Если update не содержит ни message, ни query, выходим.
        return ConversationHandler.END

    keyboard = [
        [InlineKeyboardButton("1. Рассмотрено ГО", callback_data='report_go')],
        [InlineKeyboardButton("2. Остаток", callback_data='report_ostatok')],
        [InlineKeyboardButton("3. Перенаправлено", callback_data='report_perenapravleno')]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    # Используем edit_message_text только если есть callback (для повторного запуска)
    if update.callback_query:
        logger.debug(f"Выбранный отчет: {reply_markup}")
        await message_object.edit_text('Выберите отчет для выгрузки:', reply_markup=reply_markup)
    else:
        await message_object.reply_text('Выберите отчет для выгрузки:', reply_markup=reply_markup)
        
    return REPORT_SELECTION

async def report_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка выбора отчета, запрос способа ввода даты."""
    query = update.callback_query
    await query.answer()
    
    # Сохраняем выбранный отчет
    context.user_data['report_key'] = query.data
    report_name = query.data.replace('report_', '').upper()
    
    # Предлагаем расширенный выбор диапазона и ручной ввод
    keyboard = [
        [InlineKeyboardButton("🗓️ Последняя полная неделя (Пт-Пт)", callback_data='quick_week')],
        [InlineKeyboardButton("📅 С начала месяца", callback_data='quick_month_start')],
        [InlineKeyboardButton("🗓️ С начала года", callback_data='quick_year_start')],
        # [InlineKeyboardButton("➡️ Последние 7 дней", callback_data='quick_7')],
        # [InlineKeyboardButton("➡️ Последние 30 дней", callback_data='quick_30')],
        [InlineKeyboardButton("✍️ Ввести вручную", callback_data='manual_input')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    logger.info(f"Выбранный отчет: {report_name}")
    await query.edit_message_text(
        text=f"Выбран отчет **{report_name}**. Выберите период выгрузки или способ ввода:",
        reply_markup=reply_markup
    )
    logger.debug(f"Выбранный период: {reply_markup}")
    return DATE_RANGE_CHOICE # Переходим в новый стейт

async def date_range_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка выбора быстрого диапазона или ручного ввода."""
    query = update.callback_query
    await query.answer()
    
    choice = query.data
    report_key = context.user_data.get('report_key')
    
    date_to_obj = datetime.now().date()
    date_from_obj = date_to_obj # Инициализация для расчета
    range_text = ""
    
    if choice == 'manual_input':
        # Переходим к ручному вводу начальной даты
        await query.edit_message_text(
            text="Пожалуйста, введите <b>начальную дату</b> в формате ГГГГ-ММ-ДД (например, 2025-09-19):",
            parse_mode=ParseMode.HTML
        )
        return DATE_FROM 

    elif choice == 'quick_week':
        # Последняя полная неделя (пятница по пятницу)
        # 0=ПН, 4=ПТ. Ищем предыдущую пятницу (конец периода).
        
        # Разница в днях между сегодня и последней пятницей.
        days_to_subtract = (date_to_obj.weekday() - 4) % 7
        
        # Если сегодня пятница, days_to_subtract будет 0. Для "полной" недели
        # берем предыдущую пятницу, т.е. 7 дней назад.
        if days_to_subtract == 0:
            days_to_subtract = 7
            
        date_to_obj = date_to_obj - timedelta(days=days_to_subtract)
        date_from_obj = date_to_obj - timedelta(days=7) # Пятница 7 дней назад
        
        range_text = f"Последняя полная неделя (Пт-Пт) с {date_from_obj.strftime('%Y-%m-%d')} по {date_to_obj.strftime('%Y-%m-%d')}"

    elif choice == 'quick_month_start':
        # С начала текущего месяца по сегодня
        date_from_obj = date_to_obj.replace(day=1)
        range_text = f"С начала месяца: с {date_from_obj.strftime('%Y-%m-%d')} по {date_to_obj.strftime('%Y-%m-%d')}"

    elif choice == 'quick_year_start':
        # С начала текущего года по сегодня
        date_from_obj = date_to_obj.replace(month=1, day=1)
        range_text = f"С начала года: с {date_from_obj.strftime('%Y-%m-%d')} по {date_to_obj.strftime('%Y-%m-%d')}"

    elif choice.startswith('quick_'):
        # Обработка существующих быстрых диапазонов (7 и 30 дней)
        days = int(choice.replace('quick_', ''))
        date_from_obj = date_to_obj - timedelta(days=days)
        range_text = f"Последние {days} дней: с {date_from_obj.strftime('%Y-%m-%d')} по {date_to_obj.strftime('%Y-%m-%d')}"
        
    # Сохраняем рассчитанные даты
    context.user_data['date_from'] = date_from_obj.strftime('%Y-%m-%d')
    context.user_data['date_to'] = date_to_obj.strftime('%Y-%m-%d')
    logger.info(f"Выбранный период: {date_from_obj.strftime('%Y-%m-%d')} -> {date_to_obj.strftime('%Y-%m-%d')}")
    
    # Пропускаем ручной ввод, переходим к следующему шагу (DECISION_SELECTION или generate_report)
    if report_key == 'report_go':
        # Если это отчет "Рассмотрено ГО", запрашиваем опцию "Подписант"
        keyboard = [
            [InlineKeyboardButton("Включить подписанта (Да)", callback_data='decisions_yes')],
            [InlineKeyboardButton("Не включать подписанта (Нет)", callback_data='decisions_no')]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        logger.debug(f"Подписант: {reply_markup}")
        logger.info(f'Период выбран: {range_text}.')
        await query.edit_message_text(
            text=f'Период выбран: {range_text}. Включить в отчет данные по подписантам?',
            reply_markup=reply_markup
        )
        return DECISION_SELECTION
    else:
        # Для других отчетов сразу генерируем
        await query.edit_message_text(text=f"{range_text}. Начинаю генерацию отчета...")
        # is_callback=True, так как это кнопка
        await generate_report(update, context, is_callback=True) 
        return ConversationHandler.END
    
    return DATE_RANGE_CHOICE 

async def date_from_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка ввода начальной даты, запрос конечной даты (только при ручном вводе)."""
    date_str = update.message.text.strip()
    try:
        # Проверка и преобразование формата
        datetime.strptime(date_str, '%Y-%m-%d')
        context.user_data['date_from'] = date_str
        
        await update.message.reply_text(
            f"Начальная дата: <b>{date_str}</b>. Теперь введите <b>конечную дату</b> в формате ГГГГ-ММ-ДД (например, 2025-09-26):",
            parse_mode=ParseMode.HTML,
            # Скрываем стандартную клавиатуру, если она была открыта
            reply_markup=ReplyKeyboardRemove()
        )
        return DATE_TO
    except ValueError:
        await update.message.reply_text(
            'Неверный формат даты. Пожалуйста, введите дату в формате ГГГГ-ММ-ДД:'
        )
        return DATE_FROM

async def date_to_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка ввода конечной даты, запрос опции Подписанта или генерация отчета (только при ручном вводе)."""
    date_str = update.message.text.strip()
    try:
        datetime.strptime(date_str, '%Y-%m-%d')
        context.user_data['date_to'] = date_str
        
        report_key = context.user_data.get('report_key')

        if report_key == 'report_go':
            # Если это отчет "Рассмотрено ГО", запрашиваем опцию "Подписант"
            keyboard = [
                [InlineKeyboardButton("Включить подписанта (Да)", callback_data='decisions_yes')],
                [InlineKeyboardButton("Не включать подписанта (Нет)", callback_data='decisions_no')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await update.message.reply_text(
                'Включить в отчет данные по подписантам?',
                reply_markup=reply_markup
            )
            return DECISION_SELECTION
        else:
            # Для других отчетов сразу генерируем
            # is_callback=False, так как здесь ввод даты через Message
            await generate_report(update, context, is_callback=False) 
            return ConversationHandler.END # Завершаем диалог
            
    except ValueError:
        await update.message.reply_text(
            'Неверный формат даты. Пожалуйста, введите дату в формате ГГГГ-ММ-ДД:'
        )
        return DATE_TO
    
async def decision_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обработка выбора "Подписант" и генерация отчета."""
    query = update.callback_query
    await query.answer()
    
    context.user_data['decisions'] = True if query.data == 'decisions_yes' else False
    
    # Генерируем отчет
    await query.edit_message_text(text="Начинаю генерацию отчета...")
    await generate_report(update, context, is_callback=True)
    
    return ConversationHandler.END # Завершаем диалог

async def generate_report(update: Update, context: ContextTypes.DEFAULT_TYPE, is_callback=False):
    """Генерация DataFrame, создание XLSX, отправка пользователю и возврат в Главное меню."""
    
    report_key = context.user_data.get('report_key')
    date_from = context.user_data.get('date_from')
    date_to = context.user_data.get('date_to')
    decisions = context.user_data.get('decisions', False) # По умолчанию False
    
    # Определяем, куда отправлять сообщения (chat_id)
    # Используем message.chat_id, если available, иначе берем из query
    sender = update.callback_query.message.chat_id if is_callback else update.message.chat_id

    logger.info(f"TOTAL chat_id: {update.callback_query.message.chat_id}, report_key: {report_key}, date_from: {date_from}, date_to: {date_to}, decisions: {decisions}")

    try:
        # 1. Получение данных (вызов ваших функций)
        df: pd.DataFrame
        report_name: str
        if report_key == 'report_go':
            df = await get_report_rassmotreno_go(date_from=date_from, date_to=date_to, decisions=decisions)
            df = make_readable(df)
            report_name = "Рассмотрено_ГО"
        elif report_key == 'report_ostatok':
            df = await get_report_ostatok(date_from=date_from, date_to=date_to)
            df = make_readable(df)
            report_name = "Остаток"
        elif report_key == 'report_perenapravleno':
            df = await get_report_perenapravleno(date_from=date_from, date_to=date_to)
            df = make_readable(df)
            report_name = "Перенаправлено"
        else:
            # Обработка ошибки
            await context.bot.send_message(chat_id=sender, text="Ошибка: Неизвестный тип отчета.")
            return

        # 2. Создание XLSX файла в памяти (BytesIO)
        output = BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, index=False, sheet_name=report_name)
        output.seek(0)
        
        # 3. Подготовка сообщения и имени файла
        file_name = f"{report_name}_{date_from}_to_{date_to}.xlsx"
        row_count = df.shape[0]
        
        # Используем HTML разметку для безопасности
        caption = (
            f"<b>Отчет: {report_name}</b>\n"
            f"Период: с {date_from} по {date_to}\n"
            f"Количество строк: <b>{row_count}</b>\n"
            f"Подписант: {'Да' if report_key == 'report_go' and decisions else 'Не применимо' if report_key != 'report_go' else 'Нет'}"
        )

        # 4. Отправка файла
        await context.bot.send_document(
            chat_id=sender, 
            document=output, 
            filename=file_name, 
            caption=caption,
            # Меняем на HTML для устранения ошибки парсинга
            parse_mode=ParseMode.HTML 
        )

        if report_key == 'report_perenapravleno':
            signer_column = 'Подписант переадресации'
            
            if signer_column in df.columns:
                try:
                    # Расчет топ-20 подписантов
                    top_signers_series = df[signer_column].value_counts().head(20)
                    
                    # Преобразование Pandas Series в форматированную строку (Plain Text / HTML code)
                    top_signers_text = top_signers_series.to_string(header=False)
                    
                    # Формируем отдельное сообщение с результатами
                    signer_message = (
                        f"<b>Аналитика по отчету '{report_name}':</b>\n\n"
                        f"Топ-20 подписантов переадресации:\n"
                        f"<code>{top_signers_text}</code>" # Используем <code> для моноширинного текста
                    )
                    
                    await context.bot.send_message(
                        chat_id=sender,
                        text=signer_message,
                        parse_mode=ParseMode.HTML
                    )
                except Exception as top_e:
                    logger.error("Error calculating or sending top signers: %s", top_e)
                    await context.bot.send_message(
                        chat_id=sender,
                        text="Внимание: Не удалось рассчитать или отправить Топ-20 подписантов. См. логи для деталей."
                    )
    
    except Exception as e:
        logger.error("Error generating report: %s", e)
        await context.bot.send_message(
            chat_id=sender, 
            text=f"Произошла ошибка при генерации отчета: {e}. Попробуйте еще раз с помощью /start."
        )
        
    # --- ЛОГИКА ВОЗВРАТА В ГЛАВНОЕ МЕНЮ ---
    
    # 5. Очистка данных пользователя
    context.user_data.clear()

    # 6. Возврат в главное меню
    # Убираем неработающие кнопки и даем явную инструкцию
    await context.bot.send_message(
        chat_id=sender,
        text='✅ Отчет отправлен. Для начала нового отчета используйте команду /start.'
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Обрабатывает команду /cancel и завершает диалог."""
    user = update.message.from_user
    logger.info("User %s canceled the conversation.", user.first_name)
    await update.message.reply_text(
        'Генерация отчета отменена. Используйте /start для начала.',
        reply_markup=ReplyKeyboardRemove()
    )
    return ConversationHandler.END

# --- Главная функция ---

def main() -> None:
    """Запуск бота."""
    application = Application.builder().token(BOT_TOKEN).build()

    # ConversationHandler для пошагового сбора данных
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler('start', start)],
        
        states={
            REPORT_SELECTION: [CallbackQueryHandler(report_selected, pattern='^report_')],
            
            # НОВОЕ СОСТОЯНИЕ: Выбор быстрого диапазона или ручного ввода
            DATE_RANGE_CHOICE: [CallbackQueryHandler(date_range_choice, pattern='^quick_|^manual_input')],
            
            # MessageHandler для приема текстового ввода даты (ручной ввод)
            DATE_FROM: [MessageHandler(filters.TEXT & ~filters.COMMAND, date_from_input)],
            
            DATE_TO: [MessageHandler(filters.TEXT & ~filters.COMMAND, date_to_input)],
            
            DECISION_SELECTION: [CallbackQueryHandler(decision_selected, pattern='^decisions_')]
        },
        
        fallbacks=[CommandHandler('cancel', cancel)]
    )

    application.add_handler(conv_handler)

    # Запуск бота
    print("Bot is running...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == '__main__':
    main()
