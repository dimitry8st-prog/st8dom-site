#!/usr/bin/env python3
"""Render six Russian portfolio demos. Requires local Piper, Piper voice, Pillow and FFmpeg.
Example: python docs/portfolio/scripts/render-portfolio-seven.py --model path/to/model.onnx --captures path/to/shots
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from importlib.machinery import SourceFileLoader
from pathlib import Path
import math
import re
import subprocess as sp
import sys
import tempfile
import textwrap
import wave

styles=SourceFileLoader('styles',str(Path(__file__).with_name('render-portfolio-concepts.py'))).load_module()
CASES={
'life-os': ('Life-OS','От источника к заметке',[
('Исходный материал','Учебная памятка','Ссылка остаётся рядом','Когда источников много, важно не только сохранить материал, но и понять, откуда взялся каждый вывод.'),
('Извлечение','Фрагмент первоисточника','Автор · дата · цитата','В этой демонстрации открываем учебную памятку и выделяем фрагмент, по которому можно проверить вывод.'),
('Классификация','Редактура и проверка','Метки предложены','Система показывает возможные метки и место заметки. Предложенная тема не считается утверждённой автоматически.'),
('Связанная заметка','Первичный источник','Два учебных совпадения','Структура заметки сохраняет ссылку на источник. По учебному запросу находим её и связанную памятку.'),
('Откройте демо','Пройдите шаги сами','Личное хранилище не подключено','Попробуйте путь от источника до поиска. Это пример на тестовых материалах: ваше хранилище не подключается.')]),
'meeting-360': ('Встреча 360','Из разговора в проверяемый отчёт',[
('Учебная встреча','Команда обсуждает макет','Участники А и Б','После встречи важно отделить решения от предложений и сохранить ответственных за дальнейшие действия.'),
('Расшифровка','Реплики с отметкой времени','Учебный фрагмент','Открываем вымышленную расшифровку. У каждой реплики есть отметка времени, по которой можно сверить итог.'),
('Договорённость','Подготовить и проверить','Два подтверждённых шага','Из разговора выделяем два действия: подготовить макет и проверить его. За каждым закреплён участник.'),
('Открытый вопрос','Срок не согласован','Не подставляем дату','Третий вопрос оставляем открытым: у него нет согласованного срока. Черновик отчёта это явно показывает.'),
('Откройте демо','Сверьте отчёт с репликами','Аудио не загружается','Пройдите разбор учебной встречи сами. Записи не загружаются, а задачи никуда не отправляются.')]),
'medbot-ai': ('MedBot-AI','Концепт карточки медицинского источника',[
('Поиск источника','Учебный каталог','Без данных пациентов','В медицинской информационной системе важно знать, какой источник стоит за найденным фрагментом.'),
('Карточка документа','Версия · раздел · дата','Документ вымышленный','Показываем концепт карточки: название документа, дата проверки, раздел и короткая выдержка. Материал вымышленный.'),
('Проверка','Достаточно ли сведений?','Отдельный статус','Поисковый результат отделён от проверки. Само наличие записи не подтверждает её применимость.'),
('Неполная карточка','Нет даты версии','Вывод не формируется','Если даты источника нет, интерфейс отмечает нехватку данных и не показывает клинический вывод.'),
('Откройте демо','Сравните две карточки','Не медицинская рекомендация','Сравните две учебные карточки. Это интерфейсный концепт, а не диагностика, назначение или работающий медицинский поиск.')]),
'lingua-360': ('DIS Lingua 360','Первое знакомство на двух языках',[
('Выбор языка','Английский или испанский','Один короткий урок','Начнём с одной простой ситуации: нужно представиться собеседнику. Выбираем английский или испанский.'),
('Пример','Фраза и произношение','Подсказка на экране','На экране появится короткая фраза и текстовая подсказка к произношению. Микрофон не нужен.'),
('Проверка смысла','Выберите перевод','Один ответ из трёх','Выберите подходящий перевод, а затем сравните его с разбором. Можно сразу повторить упражнение.'),
('Смена языка','Та же ситуация','Другой шаблон фразы','Переключите язык: ситуация не меняется, но знакомство строится на другом языковом шаблоне.'),
('Откройте демо','Пройдите мини-урок','Речь не записывается','Пройдите оба варианта. Демонстрация проверяет выбор ответа, но не оценивает вашу речь и не хранит прогресс.')]),
'sar-gpt-analyzer': ('SAR GPT Analyzer','Учебная предобработка растра',[
('Метаданные слоя','Формат и геопривязка','Используется учебный пример','Перед анализом растра важно проверить его формат, систему координат и способ записи значений.'),
('Сводка','Четыре тестовых значения','Не спутниковый снимок','В примере всего четыре синтетических значения. Сводка показывает минимум, максимум и среднее.'),
('Преобразование','Амплитуда или интенсивность','Учебный расчёт в децибелах','Тип исходных значений определяет формулу пересчёта в децибелы. В демонстрации можно сравнить режимы.'),
('Не хватает данных','Система координат неизвестна','Результат требует проверки','При неизвестной системе координат слой остаётся на проверке. Демонстрация не обнаруживает объекты на снимках.'),
('Откройте демо','Сравните режимы расчёта','Реальные растры не загружаются','Откройте учебный пример. Обработка реального растра выполняется отдельно, а автоматическая интерпретация остаётся в планах.')]),
'onboardflow-ai': ('OnboardFlow AI','Адаптация по проверенным правилам',[
('Этап адаптации','День · неделя · месяц','Учебная компания','Новому сотруднику важно понять, что делать сегодня и к кому обратиться при нестандартной ситуации.'),
('Первый день','Доступы и наставник','Чек-лист из учебной базы','Откроем первый день. Проверим список действий и посмотрим, из какого учебного раздела он получен.'),
('Следующий этап','Первая задача и отчёт','Контрольный список меняется','На первой неделе список меняется: появляются учебная задача и разговор с наставником о результате.'),
('Исключение','Кадровый вопрос','Нужен ответственный сотрудник','Индивидуальный кадровый вопрос не решается по общему шаблону. В примере указан маршрут к ответственному сотруднику.'),
('Откройте демо','Смените этап и отметьте действия','Отметки никуда не отправляются','Смените этап и отметьте действия сами. Данные не отправляются кадровой службе и исчезают после перезагрузки.')])
}

def ff(*args):
    sp.run(['ffmpeg','-hide_banner','-loglevel','error','-y',*map(str,args)], check=True)

def stamp(t):
    m,s=divmod(round(t*1000),60000)
    return f'00:{m:02}:{s//1000:02}.{s%1000:03}'

def run_case(slug, model, shots, voice_only):
    name, tag, scenes = CASES[slug]
    base=f'{slug}-showcase-ru'
    video=Path('static/video', base+'.mp4')
    audio=Path('static/audio', base+'-voice-only.mp3')
    vtt=Path('static/subtitles', base+'.vtt')
    with tempfile.TemporaryDirectory(prefix='dis-showcase-') as td:
        tmp=Path(td)
        if not (audio.exists() and vtt.exists()):
            narratives=tmp/'phrases.txt'
            narratives.write_text('\n'.join(x[3] for x in scenes)+'\n')
            sp.run([sys.executable,'-m','piper','-m',str(model),'-i',str(narratives),'-d',str(tmp),'--sentence-silence','0.06','--length-scale','1.04'],check=True)
            generated=sorted(tmp.glob('*.wav'))
            if len(generated)!=5:
                raise RuntimeError(f'{slug}: expected one WAV per scene, got {len(generated)}')
            t=0; captions=['WEBVTT','']; clip_list=[]
            for n,(wav_path,scene) in enumerate(zip(generated,scenes)):
                with wave.open(str(wav_path),'rb') as wav:
                    duration=wav.getnframes()/wav.getframerate()
                token=tmp/f'part{n}.wav'
                ff('-i',wav_path,'-af','apad=pad_dur=0.36','-ar',48000,token)
                clip_list.append(f"file '{token}'")
                captions.extend([f'{stamp(t)} --> {stamp(t+duration)}',textwrap.fill(scene[3], 61),''])
                t += duration+0.36
            (tmp/'audio.txt').write_text('\n'.join(clip_list)+'\n')
            ff('-f','concat','-safe','0','-i',tmp/'audio.txt','-af','loudnorm=I=-17:TP=-1.5:LRA=7','-ar',48000,'-c:a','libmp3lame','-b:a','112k',tmp/'narration.mp3')
            audio.write_bytes((tmp/'narration.mp3').read_bytes())
            vtt.write_text('\n'.join(captions),encoding='utf-8')
        if voice_only:
            return
        times=[int(m)*60+float(s) for m,s in re.findall(r'00:(\d\d):(\d\d\.\d+) -->',vtt.read_text())]
        last=re.findall(r'--> 00:(\d\d):(\d\d\.\d+)',vtt.read_text())[-1]
        end=int(last[0])*60+float(last[1])
        length=max(35,math.ceil(end+2.25))
        if length>60:
            raise RuntimeError(f'{slug}: voice too long ({length}s)')
        cuts=times+[length]
        for n,k in enumerate(('first','second','mobile'),start=1):
            if shots and (source:=shots/f'{slug}-{k}.png').is_file():
                (tmp/f'{slug}-{n}.png').write_bytes(source.read_bytes())
        entries=[]
        for i in range(5):
            duration=cuts[i+1]-cuts[i]
            for p,dwell in enumerate((0.42,0.63,duration-1.05)):
                frame=styles.frame(name,tag,[x[:3] for x in scenes],i,p,slug,tmp if shots else None)
                still=tmp/f'{i}-{p}.jpg'
                frame.save(still,quality=92,subsampling=0)
                entries.extend([f"file '{still}'",f'duration {dwell:.3f}'])
        entries.append(f"file '{still}'")
        (tmp/'frames.txt').write_text('\n'.join(entries)+'\n')
        ff('-f','concat','-safe','0','-i',tmp/'frames.txt','-i',audio,'-map','0:v','-map','1:a',
           '-vf','fps=24,format=yuv420p','-af','apad','-t',length,'-c:v','libx264','-preset','veryfast','-crf',22,
           '-threads',2,'-g',120,'-c:a','aac','-b:a','112k','-metadata:s:a:0','language=rus','-movflags','+faststart',tmp/'result.mp4')
        video.write_bytes((tmp/'result.mp4').read_bytes())
        print(slug,length,round(end,3),video.stat().st_size,flush=True)

if __name__=='__main__':
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('--model',type=Path,required=True)
    args.add_argument('--captures',type=Path)
    args.add_argument('--voice-only',action='store_true')
    args.add_argument('slugs',nargs='*')
    a=args.parse_args()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda slug:run_case(slug,a.model,a.captures,a.voice_only),a.slugs or CASES))
