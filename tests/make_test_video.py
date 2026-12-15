"""Build a synthetic test video plus English and Russian transcripts.

No download needed: the face is NASA's public-domain astronaut portrait that
ships with scikit-image. The video has two camera shots (the face drifts
slowly in the first, then jumps to the right after a cut), so it exercises
cut detection and face-following. The audio is a tone, not speech, so the
transcripts are hand-timed; this tests everything except Whisper itself.

Usage: python tests/make_test_video.py OUT_DIR
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

EN = [
    "Welcome back to the show.",
    "Today we're talking about how to learn faster.",
    "And there's a lot to cover.",
    "What is the biggest mistake people make when they study?",
    "They read the same page again and again and feel productive.",
    "But reading again is not the same as remembering.",
    "The key is to close the book and try to recall what you just read.",
    "It feels harder, and that is exactly why it works.",
    "Researchers call this the testing effect.",
    "In one study, students who tested themselves remembered 50 percent more a week later.",
    "So that's the first idea.",
    "Um, let me think about how to put the second one.",
    "Here is the second idea: spread your practice out over days.",
    "Ten minutes a day beats one long session on Sunday.",
    "Your brain needs time to forget a little, so that remembering takes effort.",
    "This is called spacing.",
    "And it works for languages, music and code.",
    "Why do so few people do it?",
    "Because cramming feels faster in the moment.",
    "You see quick progress, and then it disappears.",
    "Spacing feels slow, but the progress stays.",
    "The third idea is the simplest one.",
    "Teach what you learn to someone else.",
    "When you explain an idea out loud, you find the gaps in your own understanding.",
    "That's why teachers often say they learned the subject while teaching it.",
    "You don't need a classroom for this.",
    "A friend, a notebook or even your phone's voice recorder will do.",
    "Which brings us to the end of today's episode.",
    "Test yourself, spread it out, and teach it.",
    "Thanks for listening, and see you next week.",
]

RU = [
    "Добро пожаловать в новый выпуск.",
    "Сегодня поговорим о том, как учиться быстрее.",
    "И тема очень большая.",
    "Какая самая главная ошибка, когда люди учатся?",
    "Они перечитывают одну и ту же страницу и чувствуют себя продуктивными.",
    "Но перечитывать не значит запоминать.",
    "Главное — закрыть книгу и попробовать вспомнить, что вы только что прочитали.",
    "Это сложнее, и именно поэтому это работает.",
    "Учёные называют это эффектом тестирования.",
    "В одном исследовании студенты, которые проверяли себя, через неделю помнили на 50 процентов больше.",
    "Это первая идея.",
    "Ну, дайте подумать, как сформулировать вторую.",
    "Вот вторая идея: распределяйте практику по дням.",
    "Десять минут в день лучше, чем одно длинное занятие в воскресенье.",
    "Мозгу нужно время, чтобы немного забыть, и тогда вспоминание требует усилия.",
    "Это называется интервальным повторением.",
    "И это работает для языков, музыки и программирования.",
    "Почему так мало людей так делают?",
    "Потому что зубрёжка кажется быстрее.",
    "Вы видите быстрый прогресс, а потом он исчезает.",
    "Интервалы кажутся медленными, но прогресс остаётся.",
    "Третья идея самая простая.",
    "Объясните то, что выучили, другому человеку.",
    "Когда вы объясняете идею вслух, вы находите пробелы в собственном понимании.",
    "Поэтому учителя часто говорят, что по-настоящему поняли предмет, когда начали его преподавать.",
    "Для этого не нужен класс.",
    "Подойдёт друг, тетрадь или даже диктофон в телефоне.",
    "На этом сегодняшний выпуск подходит к концу.",
    "Проверяйте себя, распределяйте занятия и объясняйте другим.",
    "Спасибо, что слушали, до встречи через неделю.",
]

# Pauses after each sentence (seconds): longer ones mark topic boundaries.
PAUSES = [0.5, 0.4, 1.2, 0.3, 0.4, 0.4, 0.3, 0.4, 0.3, 0.6, 1.3, 0.4, 0.3, 0.3, 0.4,
          0.3, 0.6, 0.3, 0.3, 0.3, 1.4, 0.3, 0.3, 0.4, 0.4, 0.3, 0.6, 1.2, 0.4, 0.8]


def make_transcript(sentences: list[str], language: str, start: float = 1.0) -> dict:
    words, t = [], start
    for sentence, pause in zip(sentences, PAUSES):
        for token in sentence.split():
            length = 0.18 + 0.045 * len(token)  # longer words take longer to say
            words.append({"word": token, "start": round(t, 3), "end": round(t + length, 3)})
            t += length + 0.08
        t += pause
    return {"language": language, "duration": round(t + 1.0, 3), "words": words}


def make_video(out_path: str, duration: float, face_png: str) -> float:
    cut = round(duration / 2, 2)
    second = round(duration - cut, 2)
    graph = (
        f"color=c=0x1d2b4a:s=1920x1080:r=25:d={cut}[bg1];"
        f"color=c=0x24452f:s=1920x1080:r=25:d={second}[bg2];"
        f"[1:v]split[f1][f2];"
        # Shot 1: the face drifts right by 200 px over the shot.
        f"[bg1][f1]overlay=x='100+200*t/{cut}':y=90:shortest=1[s1];"
        # Shot 2: after the cut, the person sits on the right.
        f"[bg2][f2]overlay=x=1000:y=90:shortest=1[s2];"
        f"[s1][s2]concat=n=2:v=1:a=0,format=yuv420p[v];"
        # A tone that swells and fades, so loudness normalisation has work to do.
        f"sine=f=220:d={duration}:r=48000,volume='0.05+0.25*abs(sin(t/3))':eval=frame[a]"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
         "-loop", "1", "-i", face_png, "-filter_complex", graph,
         "-map", "[v]", "-map", "[a]", "-t", str(duration),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-c:a", "aac", out_path],
        check=True,
    )
    return cut


def main() -> None:
    out_dir = sys.argv[1] if len(sys.argv) > 1 else "samples"
    os.makedirs(out_dir, exist_ok=True)
    import cv2
    from skimage import data

    face = cv2.resize(cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2BGR), (900, 900))
    face_png = os.path.join(out_dir, "face.png")
    cv2.imwrite(face_png, face)

    en = make_transcript(EN, "en")
    ru = make_transcript(RU, "ru")
    duration = round(max(en["duration"], ru["duration"]) + 1, 1)
    for name, tr in (("en", en), ("ru", ru)):
        tr["duration"] = duration
        with open(os.path.join(out_dir, f"transcript_{name}.json"), "w", encoding="utf-8") as f:
            json.dump(tr, f, ensure_ascii=False, indent=1)
    cut = make_video(os.path.join(out_dir, "talk.mp4"), duration, face_png)
    with open(os.path.join(out_dir, "truth.json"), "w") as f:
        # Face centre in the source frame (face is at x=309..481 inside the 900px image).
        json.dump({"duration": duration, "cut": cut,
                   "shot1_face_x": "100 + 395 + 200*t/cut", "shot2_face_x": 1000 + 395}, f)
    print(f"wrote {out_dir}/talk.mp4 ({duration}s, cut at {cut}s) and transcripts")


if __name__ == "__main__":
    main()
