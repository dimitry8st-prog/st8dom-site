#!/usr/bin/env python3
"""Build the seven explicitly labelled concept videos with existing Russian voice.
Captions are the existing static/subtitles/<source>-ru.vtt sidecars.

Requires Pillow, FFmpeg (libx264), and DejaVu Sans. No network, APIs, or private input.
Run from the checkout root. Existing videos are not overwritten unless --replace.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from PIL import Image, ImageDraw, ImageFont, ImageOps

STAGES = ['Задача', 'Интерфейс', 'Действие', 'Результат', 'Демонстрация']
# Scene contents are illustrative UI states, not actual screenshots or model outcomes.
CASES = {
 'faq-assistant': ('FAQ-ассистент', 'База знаний и первая линия поддержки', (
  ('Вопрос клиента', 'Можно ли изменить дату доставки?', 'Учебное обращение без персональных данных'),
  ('База знаний', 'Правила доставки', 'Фрагмент: изменение даты до передачи заказа'),
  ('Ответ по источнику', 'Дата меняется до передачи заказа.', 'Ссылка в ответе: «Правила доставки»'),
  ('Сложный вопрос', 'Нужно уточнить исключение.', 'Следующий шаг: передать сотруднику'),
  ('Попробуйте демо', 'Сравните ответ из базы и передачу оператору.', 'Никаких обращений в реальную службу поддержки'),
 ), 'faq-assistant-archive'),
 'kpi-pulse': ('KPI Pulse', 'Дашборд на синтетических данных', (
  ('Данные за период', 'Выберите период и метрику', 'Демонстрационный набор данных'),
  ('Выбор показателя', 'Конверсия · LTV · Отток', 'График обновляется после смены периода'),
  ('Разбор динамики', 'Февраль → март', 'Сравнить периоды и проверить расчёт'),
  ('Пояснение к графику', 'Изменение видно на графике.', 'Цифры условные, не результаты клиента'),
  ('Откройте дашборд', 'Попробуйте фильтры и вопросы к данным.', 'Для внедрения нужны достоверные источники'),
 ), 'kpi-pulse'),
 'multimodal-ai-assistant': ('Multimodal AI Assistant', 'Одна точка входа для разных форматов', (
  ('Входящее сообщение', 'Как получить данные из разных файлов?', 'Условный сценарий в стиле Telegram'),
  ('Форматы', 'Текст · PDF · Фото · Голос', 'Для каждого формата свой обработчик'),
  ('Разбор PDF', 'Вход: демонстрационный документ', 'Обработчик извлекает текстовый слой'),
  ('Ответ', 'Текст из условного файла показан в чате.', 'В демонстрации нет конфиденциальных документов'),
  ('Попробуйте демо', 'Переключите формат входных данных.', 'Показаны примеры, а не работа с вашими файлами'),
 ), 'multimodal-ai-assistant'),
 'psychologist-landing': ('Лендинг психолога', 'Частная практика: адаптивный сайт', (
  ('Первый визит', 'Чего ожидать от консультации?', 'Структура страницы отвечает на вопросы заранее'),
  ('Страница специалиста', 'Услуги · Стоимость · Вопросы', 'Пример навигации по одностраничному сайту'),
  ('Просмотр с телефона', 'Перейти к разделу «Первая встреча»', 'Информация доступна без записи и регистрации'),
  ('Ограничение', 'Это демонстрация, а не запись на приём.', 'Имя, биография и отзывы показаны как примеры'),
  ('Откройте сайт', 'Проверьте разделы и мобильное меню.', 'Через форму можно обсудить адаптацию сайта'),
 ), 'psychologist-landing'),
 'rag-chromadb-cache': ('RAG с ChromaDB', 'Поиск по документам и кеширование', (
  ('Вопрос', 'Как изменить адрес доставки?', 'Открытый пример на учебных документах'),
  ('Источники', 'Векторный поиск ChromaDB', 'Условный источник: «Порядок доставки»'),
  ('Ответ с опорой на текст', 'До передачи отправления — через поддержку.', 'Фрагмент источника доступен для проверки'),
  ('Повтор запроса', 'Ответ уже есть в кеше.', 'Повторный поиск в сценарии не выполняется'),
  ('Попробуйте демо', 'Задайте вопрос и повторите его.', 'Проверьте источник и поведение кеша'),
 ), 'rag-chromadb-cache'),
 'telegram-bot': ('QuickReply', 'Первая линия поддержки в Telegram', (
  ('Входящее обращение', 'Где можно оформить заказ?', 'Условная переписка, не обращения клиентов'),
  ('Типовой вопрос', 'Проверить совпадение с базой FAQ', 'При совпадении — готовый ответ из базы'),
  ('Нет ответа в базе', 'Предусмотрено обращение к GigaChat.', 'На сайте показан учебный сценарий'),
  ('Передача человеку', 'Нужна помощь сотрудника.', 'Контекст диалога позволяет продолжить разговор'),
  ('Попробуйте демо', 'Сравните типовой вопрос и передачу.', 'Перед запуском проверьте актуальность FAQ'),
 ), 'telegram-bot'),
 'telegram-rag-bot': ('Telegram RAG Bot', 'Ответы по документам со ссылкой на источник', (
  ('Запрос сотрудника', 'Сколько дней хранится посылка?', 'Правила берутся из учебного справочника'),
  ('Поиск по смыслу', 'FAISS: найден фрагмент о сроке хранения', 'Условный источник: «Справочник», раздел 3'),
  ('Подготовка ответа', 'Контекст найден и приложен к вопросу.', 'Модель публичного демо не вызывается'),
  ('Ответ и источник', 'Сверьте формулировку с разделом 3.', 'Используются синтетические документы'),
  ('Попробуйте демо', 'Проверьте ответ и найденный фрагмент.', 'Реальные корпоративные документы не нужны'),
 ), 'telegram-rag-bot'),
}

REG = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
BOLD = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
W, H, DURATION = 1920, 1080, 35
NAVY, INK, SURFACE, LINE = '#0a1535', '#101e46', '#192c5b', '#324772'
WHITE, MUTED, ORANGE = '#f6f7fc', '#beccec', '#ff9a51'


def f(size, bold=False):
    return ImageFont.truetype(BOLD if bold else REG, size)


def draw_text(d, pos, s, size, color, *, bold=False, max_width=None):
    font = f(size, bold)
    while max_width and d.textlength(s, font) > max_width:
        size -= 1
        font = f(size, bold)
    d.text(pos, s, fill=color, font=font, anchor='lt')


def vignette(d, slug, stage, phase):
    """Schematic UI inset; a different affordance for each case family."""
    x0, y0 = 1377, 485
    d.rounded_rectangle((x0, y0, 1743, 780), radius=20, fill="#152752", outline=LINE, width=2)
    if slug == 'kpi-pulse':
        draw_text(d, (1405, 508), 'ДЕМО-ГРАФИК', 18, MUTED, bold=True)
        for i in range(4):
            y = 566+42*i
            d.line((1405,y,1713,y), fill=LINE, width=1)
        vals = [51,84,65,112,94,135]
        for i,height in enumerate(vals[:2+min(stage,2)+phase]):
            x=1406+i*50; y=720-height
            d.rounded_rectangle((x,y,x+33,720), radius=6, fill=ORANGE if i==stage else '#668ed8')
        for i,name in enumerate(('Янв','Фев','Мар')):
            draw_text(d,(1405+i*104,740),name,19,MUTED)
    elif slug == 'psychologist-landing':
        d.rounded_rectangle((1448,507,1670,757), radius=22, fill=NAVY, outline=LINE, width=3)
        d.rounded_rectangle((1464,523,1654,738), radius=13, fill='#e9e9f9')
        d.line((1483,551,1547,551),fill='#464771',width=4)
        for i in range(3):
            d.line((1620,543+i*6,1636,543+i*6),fill='#464771',width=2)
        draw_text(d,(1482,575),'Первая',20,'#131d44',bold=True)
        draw_text(d,(1482,600),'встреча',20,'#131d44',bold=True)
        d.ellipse((1591,579,1636,624),fill='#b9bade')
        for i in range(3):
            yy=638+i*11
            d.rounded_rectangle((1483,yy,1600-i*14,yy+4), radius=2, fill='#a1a5c5')
        d.rounded_rectangle((1482,688,1637,719), radius=6, fill='#e0b0a1' if phase else '#c8c8df')
    elif slug == 'multimodal-ai-assistant':
        for i, label in enumerate(('ТЕКСТ','PDF','ФОТО','ГОЛОС')):
            yy=511+i*61; active=(i==[0,0,1,1,3][stage])
            d.rounded_rectangle((1406,yy,1713,yy+47), radius=11, fill=INK, outline=ORANGE if active else LINE, width=2)
            d.rounded_rectangle((1419,yy+11,1443,yy+35), radius=5, fill=ORANGE if active else '#668ed8')
            draw_text(d,(1460, yy+13),label,20,WHITE if active else MUTED,bold=active)
    else:
        search = slug in {'rag-chromadb-cache','telegram-rag-bot'}
        draw_text(d, (1405, 508), 'ФРАГМЕНТЫ' if search else 'ДЕМО-ЧАТ', 18, MUTED, bold=True)
        for row in range(min(4,2+phase+(stage>2))):
            yy=550+52*row
            left=1407 if search or row%2==0 else 1455
            right=1713 if search or row%2==1 else 1665
            highlight=(row==2 and stage>=2)
            d.rounded_rectangle((left,yy,right,yy+39),radius=10,fill='#304875' if highlight else INK,outline=ORANGE if highlight else LINE,width=2)
            if search:
                draw_text(d,(left+12,yy+8),f'0{row+1}',16,ORANGE if highlight else MUTED,bold=True)
            a=left+(48 if search else 14)
            d.rounded_rectangle((a,yy+14,right-58,yy+19),radius=3,fill='#6e8ac3')
            d.rounded_rectangle((a,yy+23,right-102,yy+28),radius=3,fill=LINE)


def frame(name, tagline, scenes, stage, phase, slug, captures=None):
    im = Image.new('RGB', (W, H), NAVY)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, 13), fill=ORANGE)
    d.text((112, 52), 'ДИС  /  ПОРТФОЛИО', fill=MUTED, font=f(25, True))
    d.rounded_rectangle((1415, 47, 1808, 109), radius=25, outline=ORANGE, width=2)
    draw_text(d, (1450, 66), 'ДЕМО / КОНЦЕПТ', 33, ORANGE, bold=True)
    draw_text(d, (112, 128), name, 76, WHITE, bold=True, max_width=1600)
    draw_text(d, (115, 222), tagline, 35, MUTED)
    for i, stage_name in enumerate(STAGES):
        y = 334 + 100*i
        color = ORANGE if stage == i else MUTED
        d.rounded_rectangle((112, y, 494, y+80), radius=18, fill=SURFACE if i == stage else INK)
        draw_text(d, (135,y+23), f'{i+1:02}', 28, color, bold=True)
        draw_text(d, (203,y+23), stage_name, 28, WHITE if stage == i else MUTED, bold=(i==stage))
    d.rounded_rectangle((536, 302, 1808, 855), radius=30, fill=INK, outline=LINE, width=3)
    for i in range(3):
        x = 572+i*27
        d.ellipse((x, 341, x+12, 353), fill=ORANGE if i == 0 else LINE)
    draw_text(d, (674, 334), 'СЦЕНАРИЙ  /  ПРИМЕР ИНТЕРФЕЙСА', 21, MUTED, bold=True)
    d.line((570,380,1774,380), fill=LINE, width=2)
    view, subject, detail = scenes[stage]
    draw_text(d, (595, 427), view, 39, ORANGE, bold=True, max_width=1130)
    shot = (captures / f'{slug}-{[1, 1, 2, 3, 3][stage]}.png') if captures else None
    if shot and shot.is_file():
        with Image.open(shot) as source:
            preview = ImageOps.contain(source.convert('RGB'), (622, 350), Image.Resampling.LANCZOS)
        d.rounded_rectangle((1105, 414, 1760, 823), radius=15, fill='#07132b', outline=LINE, width=2)
        draw_text(d, (1123,437), 'СНИМОК ДЕМОНСТРАЦИИ', 17, MUTED, bold=True)
        im.paste(preview,(1105+(655-preview.width)//2,466+(345-preview.height)//2))
        right = 1083
    else:
        vignette(d, slug, stage, phase)
        right = 1358
    # Reveal the card progressively, then highlight the outcome, providing a visual action.
    if phase >= 0:
        d.rounded_rectangle((593, 511, right, 626), radius=18, fill=SURFACE)
        draw_text(d, (626, 547), subject, 42, WHITE, bold=True, max_width=right-662)
    if phase >= 1:
        d.rounded_rectangle((593, 655, right, 754), radius=18, fill='#283963', outline=ORANGE if stage==4 else LINE, width=2)
        draw_text(d, (625, 687), detail, 31, WHITE, max_width=right-662)
    if phase >= 2:
        c = ORANGE if stage == 4 else '#96dcbd'
        draw_text(d,(606,791),'ОТКРОЙТЕ ДЕМО НА СТРАНИЦЕ КЕЙСА' if stage == 4 else f'ЭТАП {stage+1} ИЗ 5',23,c,bold=True)
    for i in range(5):
        x = 536 + i*258
        d.rounded_rectangle((x, 884, x+239, 892), radius=4, fill=ORANGE if i <= stage else LINE)
    d.line((112,937,1808,937),fill=LINE,width=2)
    draw_text(d, (112, 976), 'st8dom.ru', 30, WHITE, bold=True)
    draw_text(d, (1300, 979), 'Снимки демо · тестовые данные' if shot and shot.is_file() else 'Иллюстрация · не запись интерфейса', 24, MUTED, max_width=510)
    return im


def render(slug, payload, replace, captures):
    name, tagline, scenes, source = payload
    dst = Path('static/video', f'{slug}-concept-ru.mp4')
    if dst.exists() and not replace:
        return
    audio = Path('static/audio', f'{source}-voice-only.mp3')
    with TemporaryDirectory(prefix='dis-concept-') as td:
        tmp = Path(td)
        cuts = [0, 4.7, 10.5, 15.0, 22.0, DURATION]
        entries = []
        for i in range(5):
            duration = cuts[i+1]-cuts[i]
            for p, dwell in enumerate((0.45,0.65,duration-1.10)):
                image = tmp / f'{i}-{p}.jpg'
                frame(name,tagline,scenes,i,p,slug,captures).save(image,quality=93,subsampling=0)
                entries += [f"file '{image}'", f'duration {dwell:.3f}']
        entries += [f"file '{image}'"]
        (tmp/'scenes.txt').write_text('\n'.join(entries)+'\n')
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',str(tmp/'scenes.txt'),
                        '-i',str(audio),'-map','0:v','-map','1:a',
                        '-vf','fps=24,format=yuv420p','-af','apad','-t',str(DURATION),
                        '-c:v','libx264','-preset','veryfast','-crf','21','-threads','2','-g','120',
                        '-c:a','aac','-b:a','96k',
                        '-metadata:s:a:0','language=rus',
                        '-movflags','+faststart',str(tmp/'result.mp4')],check=True)
        with dst.open('wb') as out, (tmp/'result.mp4').open('rb') as src:
            while chunk := src.read(65536):
                out.write(chunk)
    print(dst, dst.stat().st_size, flush=True)


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--replace',action='store_true')
    args.add_argument('--captures',type=Path,help='Optional locally captured PNGs named <slug>-{1,2,3}.png')
    args.add_argument('slugs',nargs='*')
    opts = args.parse_args()
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda slug: render(slug, CASES[slug], opts.replace, opts.captures), opts.slugs or CASES))
