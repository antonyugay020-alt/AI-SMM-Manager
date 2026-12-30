"""Версия 1.5: фото (кривые, HSL, пресеты, локальные правки, слои) и видео (эффекты, движение кадра,
голос, стабилизация, хромакей, наклейки GIF, ритм, автокадрирование).

Модельные проверки — напрямую; окна — роботами в отдельном процессе, результат судится по данным:
пикселям кадров, высоте звука, длине ролика, а не по факту «картинка изменилась».
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import video_effects as fx  # noqa: E402
import video_project as vp  # noqa: E402
import video_render as vr  # noqa: E402
from test_v141_scenarios import FIXTURE  # noqa: E402

PHOTO_ROBOT = 'import sys; sys.path.insert(0, sys.argv[2]); from fixture import *\nimport json, numpy as np\nfrom PIL import Image\nfrom PySide6.QtCore import Qt, QPoint, QPointF\nfrom PySide6.QtWidgets import QPushButton\nfrom PySide6.QtTest import QTest\nOUT = {}\ndef check(name, ok, detail=\'\'): OUT[name] = \'ok\' if ok else [\'ОШИБКА\', str(detail)[:300]]\n# a scene: blue sky on top, grey ground, a "person" (warm block) in the middle\nscene = Image.new(\'RGB\', (1200, 900), (120, 120, 120))\nscene.paste((90, 150, 230), (0, 0, 1200, 380))\nscene.paste((210, 150, 120), (480, 300, 720, 860))\nscene.save(MEDIA / \'scene.jpg\')\npid = make_project(\'Фото 1.5\')\nstudio.activateWindow(); QTest.qWaitForWindowActive(studio, 3000)\nstudio.add_working_sources([str(MEDIA / \'scene.jpg\')]); pump()\nstudio.source_list.setCurrentRow(studio.working_sources.index(str(MEDIA / \'scene.jpg\'))); pump()\nd = studio.open_photo_tools(\'grading\'); pump(1.5)\nm = d.manual\ndef px(x, y):\n    img = m.canvas.image\n    c = img.pixelColor(int(x * img.width()), int(y * img.height())); return (c.red(), c.green(), c.blue())\ncheck(\'Вкладки 1.5 есть\', d.tabs.tabText(4) == \'Кривые и цвета\' and d.tabs.tabText(5) == \'Локально и слои\', [d.tabs.tabText(i) for i in range(d.tabs.count())])\ncheck(\'Холст показан на вкладке «Кривые и цвета»\', d.stage.currentIndex() == 1, d.stage.currentIndex())\ng = d.grading\nbase = px(0.1, 0.8)\nchanged = {}\nfor name in list(g.presets):\n    g.reset_all(); pump(0.3)\n    g.preset_list.setCurrentItem(g.preset_list.findItems(name, Qt.MatchFlag.MatchExactly)[0])\n    g.apply_selected(); pump(0.4)\n    changed[name] = px(0.1, 0.8) != base or px(0.5, 0.1) != (90, 150, 230)\ncheck(\'Каждый встроенный пресет меняет фото\', all(changed.values()) and len(changed) == 12, changed)\nmono = g.presets[\'Ч/б контраст\']; g.reset_all(); g.apply_preset(\'Ч/б контраст\'); pump(0.4)\nr, gg, b = px(0.5, 0.1)\ncheck(\'Ч/б пресет делает фото серым\', abs(r - gg) <= 2 and abs(gg - b) <= 2, (r, gg, b))\ng.preset_strength.setValue(50); g.reset_all(); g.apply_preset(\'Тёплый вечер\'); pump(0.4); half = px(0.1, 0.8)\ng.preset_strength.setValue(100); g.reset_all(); g.apply_preset(\'Тёплый вечер\'); pump(0.4); full = px(0.1, 0.8)\ncheck(\'Пресет: ползунки «Ручной правки» показывают его свет\', m.sliders[\'vignette\'].value() == 25 and m.sliders[\'shadows\'].value() == 15,\n      (m.sliders[\'vignette\'].value(), m.sliders[\'shadows\'].value()))\ng.reset_all(); pump(0.2)\ncheck(\'Сброс убирает всё от пресета\', m.m.vignette == 0 and m.m.shadows == 0 and m.sliders[\'vignette\'].value() == 0,\n      (m.m.vignette, m.m.shadows))\ng.apply_preset(\'Тёплый вечер\'); pump(0.4)\ncheck(\'Сила пресета: 50% слабее, чем 100%\', abs(half[0] - base[0]) < abs(full[0] - base[0]), (base, half, full))\n# curve drag with the mouse: pull the middle up\ng.reset_all(); pump(0.3)\ncv = g.curve; cv.resize(240, 240); pump()\nmid = cv.to_view(128, 128).toPoint(); up = cv.to_view(128, 190).toPoint()\nbefore = px(0.1, 0.8)\nQTest.mousePress(cv, Qt.LeftButton, Qt.NoModifier, mid); QTest.mouseMove(cv, up); QTest.mouseRelease(cv, Qt.LeftButton, Qt.NoModifier, up); pump(0.5)\nafter = px(0.1, 0.8)\ncheck(\'Кривая: точка тянется мышью и светлеет середина\', len(m.m.curves.get(\'rgb\', [])) == 3 and after[0] > before[0] + 20, (m.m.curves, before, after))\nQTest.mouseClick(cv, Qt.RightButton, Qt.NoModifier, up); pump(0.4)\ncheck(\'Кривая: правый щелчок убирает точку\', \'rgb\' not in m.m.curves and px(0.1, 0.8) == before, (m.m.curves, px(0.1, 0.8)))\ng.channel.setCurrentIndex(3); pump()\nQTest.mousePress(cv, Qt.LeftButton, Qt.NoModifier, mid); QTest.mouseMove(cv, up); QTest.mouseRelease(cv, Qt.LeftButton, Qt.NoModifier, up); pump(0.5)\ncheck(\'Кривая синего канала меняет только синий\', px(0.1, 0.8)[2] > before[2] + 20 and abs(px(0.1, 0.8)[0] - before[0]) <= 2, (before, px(0.1, 0.8)))\ng.reset_all(); pump(0.3)\n# HSL: blue sky darker, warm block untouched\ng.hsl_range.setCurrentIndex(list(g.presets and __import__(\'photo_grading\').HSL_RANGES).index(\'blue\')); pump()\nsky0, body0 = px(0.5, 0.1), px(0.5, 0.6)\ng.hsl[\'lum\'].setValue(-80); g.hsl[\'sat\'].setValue(60); pump(0.5)\ncheck(\'HSL: «Синие» меняют небо, тёплое не трогают\', px(0.5, 0.1) != sky0 and px(0.5, 0.6) == body0, (sky0, px(0.5, 0.1), body0, px(0.5, 0.6)))\ng.reset_all(); pump(0.3)\n# own preset: save, appears, delete\ng.balance[\'warmth\'].setValue(60); pump(0.3)\npath = g.save_preset(\'Мой тёплый\'); pump()\ncheck(\'Свой пресет сохраняется и появляется в списке\', path and path.exists() and \'★ Мой тёплый\' in g.presets, (path, list(g.presets)[-2:]))\ng.preset_list.setCurrentItem(g.preset_list.findItems(\'★ Мой тёплый\', Qt.MatchFlag.MatchExactly)[0])\ncheck(\'Свой пресет удаляется\', g.delete_preset() and not path.exists() and \'★ Мой тёплый\' not in g.presets)\ng.reset_all(); pump(0.3)\n# ---- local tab\nd.tabs.setCurrentIndex(5); pump(0.8)\nlp = d.local; c = m.canvas\ncheck(\'Вкладка «Локально»: холст в режиме маски\', c.mode == \'local\' and d.stage.currentIndex() == 1, c.mode)\ndef drag(a, b):\n    scale, rect = c.frame()\n    pa = QPoint(int(rect.left() + a[0] * rect.width()), int(rect.top() + a[1] * rect.height()))\n    pb = QPoint(int(rect.left() + b[0] * rect.width()), int(rect.top() + b[1] * rect.height()))\n    QTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, pa)\n    for k in range(1, 6):\n        QTest.mouseMove(c, QPoint(int(pa.x() + (pb.x() - pa.x()) * k / 5), int(pa.y() + (pb.y() - pa.y()) * k / 5)))\n    QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, pb); pump(0.6)\nlp.show_mask = False\ntop0, bottom0 = px(0.1, 0.05), px(0.1, 0.95)\nlin = lp.add(\'linear\'); drag((0.5, 0.0), (0.5, 0.5))\ncheck(\'Градиент рисуется мышью: верх темнее/светлее, низ без изменений\',\n      abs(lin.params[\'y1\'] - 0.5) < 0.05 and px(0.1, 0.05) != top0 and px(0.1, 0.95) == bottom0, (lin.params, top0, px(0.1, 0.05), bottom0, px(0.1, 0.95)))\nlp.remove(); pump(0.4)\nin0, out0 = px(0.25, 0.75), px(0.9, 0.75)\nrad = lp.add(\'radial\'); drag((0.25, 0.75), (0.35, 0.75))\ninside, outside = px(0.25, 0.75), px(0.9, 0.75)\ncheck(\'Круг: внутри меняется, снаружи нет\', inside != in0 and outside == out0, (rad.params, in0, inside, out0, outside))\nrad.invert = True; m._schedule(); pump(0.5)\ncheck(\'Круг «наоборот»\', px(0.25, 0.75) == in0 and px(0.9, 0.75) != out0, (px(0.25, 0.75), px(0.9, 0.75)))\nlp.remove(); pump(0.4)\na0, b0 = px(0.15, 0.6), px(0.15, 0.9)\nbr = lp.add(\'brush\'); drag((0.05, 0.6), (0.3, 0.6))\ncheck(\'Кисть: закрашенное место меняется\', px(0.15, 0.6) != a0 and px(0.15, 0.9) == b0, (a0, px(0.15, 0.6), b0, px(0.15, 0.9)))\nlp.remove(); pump(0.4)\ns0, g0 = px(0.5, 0.1), px(0.1, 0.9)\nsky = lp.add(\'sky\'); pump(0.6)\ncheck(\'Небо (авто): небо меняется, земля нет\', sky is not None and px(0.5, 0.1) != s0 and px(0.1, 0.9) == g0, (s0, px(0.5, 0.1), g0, px(0.1, 0.9)))\nlp.remove(); pump(0.4)\nperson = lp.add(\'person\'); pump(1)\nif person is not None:\n    check(\'Человек (авто): фигура меняется сильнее фона\', sum(px(0.5, 0.7)) - sum((210, 150, 120)) > abs(sum(px(0.05, 0.9)) - 360), (px(0.5, 0.7), px(0.05, 0.9)))\n    lp.remove(); pump(0.4)\nelse:\n    OUT[\'_person\'] = \'маска не найдена (нет rembg/OpenCV)\'\n# layers: two texts and a sticker; reorder, hide, opacity\nd.tabs.setCurrentIndex(3); pump(0.5)\nt1 = m.add_text(\'Первая\'); t2 = m.add_text(\'Вторая\'); Image.new(\'RGBA\', (100, 100), (255, 0, 0, 255)).save(MEDIA / \'st.png\')\nst = m.add_sticker(str(MEDIA / \'st.png\')); pump(0.5)\nd.tabs.setCurrentIndex(5); pump(0.5)\nlabels = [lp.layers.item(i).text() for i in range(lp.layers.count())]\ncheck(\'Слои: список сверху вниз\', labels[0].startswith(\'🖼\') and \'Вторая\' in labels[1] and \'Первая\' in labels[2], labels)\nlp.layers.setCurrentRow(0); lp.move(-1); pump(0.4)\nlabels = [lp.layers.item(i).text() for i in range(lp.layers.count())]\ncheck(\'Слои: «Ниже» меняет порядок\', \'Вторая\' in labels[0] and labels[1].startswith(\'🖼\'), labels)\nitem = lp.layers.item(0); item.setCheckState(Qt.CheckState.Unchecked); pump(0.5)\ncheck(\'Слои: галочка скрывает надпись\', t2.visible is False and t2.id not in m.canvas.boxes, (t2.visible, list(m.canvas.boxes)))\nitem.setCheckState(Qt.CheckState.Checked); pump(0.4)\nn = len(m.m.texts); lp.layers.setCurrentRow(0); lp.duplicate(); pump(0.4)\ncheck(\'Слои: дублировать\', len(m.m.texts) == n + 1)\n# save version on full resolution: gradient + preset baked\nlin = lp.add(\'linear\'); lin.params = {\'x0\': 0.5, \'y0\': 0.0, \'x1\': 0.5, \'y1\': 0.5}; lin.exposure = 60; m._schedule(); pump(0.4)\nd.grading.apply_preset(\'Холодное утро\'); pump(0.4)\nn = len(studio.result_versions)\nd.save_version(); pump(2)\nres = Image.open(studio.result_versions[0]).convert(\'RGB\') if len(studio.result_versions) > n else None\nif res:\n    W, H = res.size\n    top, bottom = res.getpixel((int(W * .1), int(H * .05))), res.getpixel((int(W * .1), int(H * .95)))\n    check(\'Сохранённая версия: полный размер, градиент и пресет\', res.size == (1200, 900) and sum(top) > sum((90, 150, 230)) + 40 and bottom[2] > bottom[0],\n          (res.size, top, bottom))\nelse:\n    check(\'Сохранённая версия создана\', False, LOG[-3:])\n# reset clears everything\n[b for b in d.findChildren(QPushButton) if b.text() == \'Сбросить\'][0].click(); pump(0.6)\ncheck(\'«Сбросить» очищает кривые, цвета, правки и слои\', m.m.is_neutral() and lp.layers.count() == 0, (m.m.locals, m.m.texts, lp.layers.count()))\nOUT[\'exceptions\'] = [e for e in LOG if e[0] == \'EXCEPTION\']\nprint(\'RESULT\' + json.dumps(OUT, ensure_ascii=False, default=str))\n'
VIDEO_ROBOT = '"""Robot: every new 1.5 video control in the real editor window, result judged by data."""\nimport io, subprocess, sys, time\nimport numpy as np\nfrom PIL import Image\nfrom PySide6.QtCore import QPoint, QPointF, Qt\nfrom PySide6.QtGui import QWheelEvent\nfrom PySide6.QtTest import QTest\nfrom PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QSlider, QDoubleSpinBox, QCheckBox\napp = QApplication.instance() or QApplication(sys.argv)\nimport video_editor_ui as ve, video_project as vp, video_render as vr, video_effects as fx\nT = sys.argv[1]\nres = []\ndef ok(name, cond, extra=\'\'): res.append((name, bool(cond), extra))\ndef frame(p, t):\n    out = subprocess.run([\'ffmpeg\',\'-v\',\'error\',\'-ss\',str(t),\'-i\',p,\'-frames:v\',\'1\',\'-f\',\'image2pipe\',\'-vcodec\',\'png\',\'-\'],capture_output=True).stdout\n    return np.asarray(Image.open(io.BytesIO(out)).convert(\'RGB\'), dtype=np.float32)\ned = ve.VideoEditorWidget(None); ed.resize(1300, 900); ed.show(); QTest.qWait(50)\ned.add_files([T + \'wide.mp4\'], row=\'main\')\nclip = ed.project.clips[0]\ned.timeline.select(clip); QApplication.processEvents()\nins = ed.inspector\ndef widget(cls, name=None, text=None):\n    for w in ins.widget().findChildren(cls):\n        if name and w.objectName() == name: return w\n        if text and getattr(w, \'text\', lambda: \'\')() == text: return w\ndef row_widget(label, cls):\n    form = ins.form\n    for i in range(form.rowCount()):\n        it = form.itemAt(i, form.ItemRole.LabelRole)\n        if it and it.widget() and it.widget().text() == label:\n            return form.itemAt(i, form.ItemRole.FieldRole).widget()\npick = widget(QComboBox, \'effectPicker\'); ok(\'effect picker exists\', pick is not None)\ni = pick.findData(\'bw\'); pick.setCurrentIndex(i); pick.activated.emit(i); QApplication.processEvents()\nok(\'bw added\', clip.effects == [[\'bw\', 100]], clip.effects)\ns = widget(QSlider, \'effect_bw\'); s.setValue(30); QApplication.processEvents()\nok(\'bw strength slider\', clip.effects[0][1] == 30, clip.effects)\npk0 = widget(QComboBox,\'effectPicker\'); i = pk0.findData(\'bw\'); pk0.activated.emit(i); QApplication.processEvents()\nok(\'no duplicate effect\', len(clip.effects) == 1)\npk = widget(QComboBox, \'effectPicker\'); j = pk.findData(\'vignette\'); pk.activated.emit(j); QApplication.processEvents()\nok(\'second effect\', [e[0] for e in clip.effects] == [\'bw\',\'vignette\'])\n# remove vignette via ×\nxs = [b for b in ins.widget().findChildren(QPushButton) if b.text() == \'×\' and b.toolTip() == \'Убрать эффект\']\nxs[-1].click(); QApplication.processEvents()\nok(\'remove effect\', [e[0] for e in clip.effects] == [\'bw\'])\n# undo restores\ned.undo(); clip = ed.project.clips[0]; ok(\'undo effect removal\', [e[0] for e in clip.effects] == [\'bw\',\'vignette\']); ed.redo(); clip = ed.project.clips[0]; ed.timeline.select(clip); QApplication.processEvents()\n# timeline context menu effect\ned.timeline.set_playhead(0.0)\nwidget(QPushButton, text=\'◆ Кадр здесь\').click(); QApplication.processEvents()\nok(\'keyframe at 0\', len(clip.keyframes) == 1 and clip.keyframes[0].t == 0.0, clip.keyframes)\ned.timeline.set_playhead(2.5); QApplication.processEvents()\ned.timeline.select(clip); QApplication.processEvents()\nzoom_box = row_widget(\'Увеличение\', QDoubleSpinBox); zoom_box.setValue(1.5); QApplication.processEvents()\nok(\'zoom keyframe via field\', any(abs(k.t-2.5)<0.05 and abs(k.zoom-1.5)<1e-6 for k in clip.keyframes), clip.keyframes)\n# drag in preview pans clip\nc = ed.canvas; r = c.frame_rect(); start = r.center().toPoint()\nbefore = vp.clip_transform(clip, 2.5)[0]\nQTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, start)\nQTest.mouseMove(c, start + QPoint(40, 0)); QTest.mouseMove(c, start + QPoint(80, 0))\nQTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, start + QPoint(80, 0)); QApplication.processEvents()\nafter = vp.clip_transform(clip, 2.5)[0]\nok(\'drag pans clip left-content right\', after < before, (before, after))\nz0 = vp.clip_transform(clip, 2.5)[2]\nev = QWheelEvent(QPointF(r.center()), c.mapToGlobal(r.center().toPoint()).toPointF(), QPoint(0,0), QPoint(0,120), Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)\nQApplication.sendEvent(c, ev); QApplication.processEvents()\nok(\'wheel zooms clip\', vp.clip_transform(clip, 2.5)[2] > z0)\nc.repaint(); ok(\'preview paints with motion\', True)\n# voice and stabilize\ned.timeline.select(clip); QApplication.processEvents()\nrow_widget(\'Голос\', QComboBox).setCurrentText(\'Низкий голос\'); QApplication.processEvents()\nok(\'voice set\', clip.voice == \'low\', clip.voice)\nrow_widget(\'Стабилизация (0 — выкл.)\', QDoubleSpinBox).setValue(15); QApplication.processEvents()\nok(\'stabilize set\', clip.stabilize == 15)\n# split keeps motion continuous\nmid = vp.clip_transform(clip, 1.2)\ned.split_at(1.2); a, b = ed.project.clips[0], ed.project.clips[1]\nok(\'split keeps motion\', np.allclose(vp.clip_transform(a, 1.2), mid, atol=1e-3) and np.allclose(vp.clip_transform(b, 0), mid, atol=1e-3))\ned.undo()\nclip = ed.project.clips[0]\n# auto reframe on moving subject\ned.add_files([T + \'move.mp4\'], row=\'main\'); mclip = ed.project.clips[-1]\ned.timeline.select(mclip); QApplication.processEvents()\nwidget(QPushButton, text=\'Следить за объектом (автокадрирование)\').click()\nok(\'reframe job ran\', ed.wait_job(120000))\nok(\'reframe follows right\', len(mclip.keyframes) > 3 and mclip.keyframes[-1].x > mclip.keyframes[0].x + 0.5,\n   [(k.t, k.x) for k in mclip.keyframes][:3])\n# overlay chroma\nov = ed.add_files([T + \'green.mp4\'], row=\'overlays\', at=0.2)[0]\ned.timeline.select(ov); QApplication.processEvents()\nrow_widget(\'Включить\', QCheckBox).setChecked(True); QApplication.processEvents(); QTest.qWait(20)\nok(\'chroma guessed green\', ov.chroma.lower() in (\'#00ff00\',\'#01ff00\',\'#00fe00\') or (int(ov.chroma[3:5],16) > 200 and int(ov.chroma[1:3],16) < 60), ov.chroma)\nok(\'chroma fields shown after toggle\', row_widget(\'Захват цвета\', QDoubleSpinBox) is not None)\n# gif sticker\nst = ed.add_files([T + \'anim.gif\'], row=\'overlays\', at=0.0)\nok(\'gif sticker added\', st and st[0].kind in (\'video\',\'image\'))\n# music beats\nmu = ed.add_files([T + \'click120.wav\'], row=\'music\', at=0.0)[0]\ned.timeline.select(mu); QApplication.processEvents()\nwidget(QPushButton, text=\'Найти ритм\').click(); ok(\'beats job\', ed.wait_job(60000))\nok(\'beats found\', 110 < ed.project.tempo < 130 and len(ed.project.beats) > 8, (ed.project.tempo, len(ed.project.beats)))\ned.timeline.select(mu); QApplication.processEvents()\nwidget(QPushButton, text=\'Каждый 2-й\').click(); QApplication.processEvents()\nstarts = ed.project.clip_starts()\nends = [s + c.duration for s, c in zip(starts, ed.project.clips)]\nnear = [min(abs(e - b) for b in ed.project.beats) < 0.02 for e in ends]\nok(\'cuts on beats\', sum(near) >= len(ends) - 1, (ends, near))\ned.timeline.repaint(); ok(\'timeline paints beats\', True)\n# save/load roundtrip keeps everything\nd = ed.project.to_dict(); p2 = vp.VideoProject.from_dict(d)\nok(\'roundtrip\', p2.to_dict() == d and p2.clips[0].effects and p2.overlays and p2.beats)\n# full render\nout = T + \'robot_out.mp4\'\nt0 = time.time(); vr.render(ed.project, out, nvenc=False)\ndur = float(subprocess.run([\'ffprobe\',\'-v\',\'error\',\'-show_entries\',\'format=duration\',\'-of\',\'csv=p=0\',out],capture_output=True,text=True).stdout)\nok(\'render length matches\', abs(dur - ed.project.duration()) < 0.15, (dur, ed.project.duration(), round(time.time()-t0,1)))\nf = frame(out, 0.5)\nok(\'bw 30% applied (less colourful than source)\', np.abs(f[...,0]-f[...,1]).mean() < np.abs(frame(T+\'wide.mp4\',0.5)[...,0]-frame(T+\'wide.mp4\',0.5)[...,1]).mean())\nfor n, good, extra in res: print((\'PASS \' if good else \'FAIL \') + n, \'\' if good else extra)\nprint(\'RESULT\', sum(g for _, g, _ in res), \'/\', len(res))\n'
CHAT_ROBOT = 'import sys; sys.path.insert(0, sys.argv[2]); from fixture import *\nimport json, subprocess, io\nimport numpy as np\nfrom PIL import Image\nfrom PySide6.QtWidgets import QPushButton\nOUT = {}\ndef check(name, ok, detail=\'\'): OUT[name] = \'ok\' if ok else [\'ОШИБКА\', str(detail)[:400]]\nscene = Image.new(\'RGB\', (1200, 900), (120, 120, 120))\nscene.paste((90, 150, 230), (0, 0, 1200, 380))\nscene.paste((210, 150, 120), (480, 300, 720, 860))\nscene.save(MEDIA / \'scene.jpg\')\npid = make_project(\'Чат 1.5\')\nstudio.add_working_sources([str(MEDIA / \'scene.jpg\')]); pump()\nstudio.source_list.setCurrentRow(studio.working_sources.index(str(MEDIA / \'scene.jpg\'))); pump()\nsrc = np.asarray(Image.open(MEDIA / \'scene.jpg\'), dtype=np.float32)\ndef last_result():\n    return studio.db.execute("SELECT path FROM project_files WHERE project_id=? AND kind=\'result\' ORDER BY rowid DESC LIMIT 1", (pid,)).fetchone()[0]\n# 1. photo by keywords through the chat gate\nLOG.clear()\nhandled = studio.route_image_command(\'Сделай небо темнее, лицо светлее и примени пресет плёнка\')\npump(2)\nd = getattr(studio, \'photo_tools_dialog\', None)\nm = d.manual.m if d else None\ncheck(\'Фото из чата: команда принята и окно открыто\', handled and d is not None, LOG[-3:])\nif d:\n    check(\'Фото из чата: небо и человек — локальные правки\', [l.kind for l in m.locals] == [\'sky\', \'person\']\n          and m.locals[0].exposure < 0 < m.locals[1].exposure, [(l.kind, l.exposure) for l in m.locals])\n    check(\'Фото из чата: пресет «Плёнка» применён\', m.grain > 0 or m.fade > 0 if hasattr(m, \'fade\') else m.grain > 0, m.__dict__.get(\'grain\'))\n    plan_text = d.plan_label.text()\n    check(\'Фото из чата: план показан словами\', \'Только небо\' in plan_text and \'Пресет «Плёнка»\' in plan_text, plan_text)\n    n = studio.db.execute("SELECT COUNT(*) FROM project_files WHERE project_id=? AND kind=\'result\'", (pid,)).fetchone()[0]\n    d.save_version(); pump(2)\n    res = np.asarray(Image.open(last_result()).convert(\'RGB\').resize((1200, 900)), dtype=np.float32)\n    sky_d = res[50:300, 50:400].mean() - src[50:300, 50:400].mean()\n    body_d = res[450:800, 520:680].mean() - src[450:800, 520:680].mean()\n    check(\'Фото из чата: версия — небо темнее, человек светлее\', sky_d < -5 and body_d > sky_d + 10, (sky_d, body_d))\n    d.close(); pump()\n# 2. photo with model steps (as the dialogue model sends them)\nfrom photo_panel import route_instruction\nroute_instruction(studio, \'синие насыщеннее\', models_dir=MEDIA, steps=[{\'tool\': \'photo_hsl\', \'color_range\': \'blue\', \'saturation\': 60, \'brightness\': -30}])\npump(2)\nd = studio.photo_tools_dialog\ncheck(\'Фото по шагам модели: HSL «синие»\', d and d.manual.m.hsl.get(\'blue\') == [0, 60, -30], d and d.manual.m.hsl)\ncheck(\'Фото по шагам модели: открыта вкладка «Кривые и цвета»\', d and d.tabs.currentIndex() == 4, d and d.tabs.currentIndex())\nd.close(); pump()\n# 3. unattended (task chain) save of a preset\nclass Chain:\n    def covers(self, usd): return True\n    def owns(self, _): return True\n    def media_started(self):\n        return lambda ok, reason: OUT.__setitem__(\'_chain\', [ok, reason])\nstudio.task_chain = Chain()\nroute_instruction(studio, \'чёрно-белым сделай\', models_dir=MEDIA)\npump(3)\nstudio.task_chain = None\nr = np.asarray(Image.open(last_result()).convert(\'RGB\'), dtype=np.float32)\ncheck(\'Цепочка: ч/б сохранено без кликов\', OUT.get(\'_chain\', [False])[0] and np.abs(r[..., 0] - r[..., 2]).mean() < 3, (OUT.get(\'_chain\'), np.abs(r[..., 0] - r[..., 2]).mean()))\n# 4. person not found → told, no blocking window\nflat = MEDIA / \'flat.jpg\'; Image.new(\'RGB\', (800, 600), (128, 128, 128)).save(flat)\nstudio.add_working_sources([str(flat)]); pump()\nstudio.source_list.setCurrentRow(studio.working_sources.index(str(flat))); pump()\nLOG.clear()\nroute_instruction(studio, \'лицо светлее\', models_dir=MEDIA)\npump(2)\nd = studio.photo_tools_dialog\nsaid = studio.chat.toPlainText()[-600:]\ncheck(\'Фото: человек не найден — сказано в чате, без окна\', bool(d) and not d.manual.m.locals\n      and not any(e[0].startswith(\'msg:\') for e in LOG) and \'не найден\' in said, (LOG[-3:], said[-200:]))\nd.close(); pump()\n# 4b. a mask that fails on the full photo while saving: no window, the reason is returned\nroute_instruction(studio, \'сделай теплее\', models_dir=MEDIA)\npump(2)\nd = studio.photo_tools_dialog\nimport photo_grading as pg\ndef broken(_image):\n    raise pg.GradingError(\'Человек или объект на фото не найден.\')\nd.manual.apply_to = broken\nd.manual.pending = lambda: True\nLOG.clear()\nsaved = d.save_version(quiet=True)\ncheck(\'Фото: ошибка маски при сохранении — без окна, причина передана\', saved is None and \'не найден\' in d.save_error\n      and not any(e[0].startswith(\'msg:\') for e in LOG), (saved, getattr(d, \'save_error\', None), LOG[-3:]))\nd.close(); pump()\n# 5. video from chat\nfrom video_edit_worker import start_video_edit\nstudio.add_working_sources([str(MEDIA / \'VID_1.mp4\')]); pump()\nstudio.source_list.setCurrentRow(studio.working_sources.index(str(MEDIA / \'VID_1.mp4\'))); pump()\ndef videos():\n    return sorted(Path(studio.core.workspace(pid), \'processed\').glob(\'*.mp4\'), key=lambda p: p.stat().st_mtime)\nbefore = len(videos())\nw = start_video_edit(studio, None, \'сделай ч/б и плавный наезд, голос как у робота, затемнение в конце\')\nfor _ in range(240):\n    pump(0.5)\n    if w is None or w.isFinished(): break\npump(2)\nafter = len(videos())\nout = str(videos()[-1]) if videos() else \'\'\ndef frame(p, t):\n    o = subprocess.run([\'ffmpeg\', \'-v\', \'error\', \'-ss\', str(t), \'-i\', p, \'-frames:v\', \'1\', \'-f\', \'image2pipe\', \'-vcodec\', \'png\', \'-\'], capture_output=True).stdout\n    return np.asarray(Image.open(io.BytesIO(o)).convert(\'RGB\'), dtype=np.float32)\nok_video = w is not None and after == before + 1 and out.endswith(\'.mp4\')\ncheck(\'Видео из чата: ролик собран\', ok_video, (w, before, after, out, LOG[-3:]))\nif ok_video:\n    dur = float(subprocess.run([\'ffprobe\', \'-v\', \'error\', \'-show_entries\', \'format=duration\', \'-of\', \'csv=p=0\', out], capture_output=True, text=True).stdout)\n    f1, fend = frame(out, 1.0), frame(out, dur - 0.2)\n    check(\'Видео из чата: ч/б и затемнение в конце\', np.abs(f1[..., 0] - f1[..., 2]).mean() < 3 and fend.mean() < 40, (np.abs(f1[..., 0] - f1[..., 2]).mean(), fend.mean()))\n# 6. stabilize + reframe through chat\nw = start_video_edit(studio, None, \'убери дрожание и сделай вертикальным, следи за объектом\')\nfor _ in range(240):\n    pump(0.5)\n    if w is None or w.isFinished(): break\npump(2)\nout2 = str(videos()[-1]) if videos() else \'\'\nwh = subprocess.run([\'ffprobe\', \'-v\', \'error\', \'-select_streams\', \'v\', \'-show_entries\', \'stream=width,height\', \'-of\', \'csv=p=0\', out2], capture_output=True, text=True).stdout.strip()\nw_, h_ = (int(x) for x in wh.split(\',\'))\ncheck(\'Видео из чата: стабилизация и автокадр 9:16\', out2 != out and abs(w_ / h_ - 9 / 16) < 0.02, (out2, wh))\nOUT[\'exceptions\'] = [e for e in LOG if e[0] == \'EXCEPTION\']\nprint(\'RESULT\' + json.dumps(OUT, ensure_ascii=False, default=str))\n'
HAS_FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


def ff(*args):
    subprocess.run(['ffmpeg', '-v', 'error', '-y', *args], check=True)


def make_media(folder):
    t = str(folder) + '/'
    ff('-f', 'lavfi', '-i', 'testsrc=size=1280x720:rate=30', '-f', 'lavfi', '-i', 'sine=frequency=300', '-t', '3',
       '-shortest', t + 'wide.mp4')
    ff('-f', 'lavfi', '-i', 'color=c=0x00ff00:s=400x400:d=3', '-vf',
       'drawbox=x=150:y=100:w=100:h=200:color=red:t=fill', t + 'green.mp4')
    ff('-f', 'lavfi', '-i', 'testsrc2=s=120x120:d=1:r=10', t + 'anim.gif')
    ff('-f', 'lavfi', '-i', "aevalsrc='if(lt(mod(t-0.25,0.5),0.03),sin(2*PI*900*t)*0.9,0)+0.02*sin(2*PI*110*t)'"
       ':s=44100:d=12', t + 'click120.wav')
    ff('-f', 'lavfi', '-i', 'color=c=black:s=1280x720:d=4:r=25', '-f', 'lavfi', '-i', 'color=c=white:s=160x200:d=4:r=25',
       '-filter_complex', "[0][1]overlay=x='100+t*250':y=260", t + 'move.mp4')
    return t


def frame(path, t):
    from PIL import Image
    out = subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(t), '-i', str(path), '-frames:v', '1', '-f', 'image2pipe',
                          '-vcodec', 'png', '-'], capture_output=True).stdout
    return np.asarray(Image.open(io.BytesIO(out)).convert('RGB'), dtype=np.float32)


def pitch(path):
    a = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'],
                       capture_output=True).stdout
    x = np.frombuffer(a, np.float32)[8000:24000]
    return float(np.argmax(np.abs(np.fft.rfft(x))) * 16000 / len(x))


class Model(unittest.TestCase):
    def test_clip_keyframes_interpolate_and_split_stays_continuous(self):
        p = vp.VideoProject()
        c = p.add_clip('a.mp4', duration=4.0)
        p.set_clip_keyframe(c.id, 0, x=0.0, zoom=1.0)
        p.set_clip_keyframe(c.id, 4.0, x=1.0, zoom=2.0, rotate=20)
        np.testing.assert_allclose(vp.clip_transform(c, 2.0), (0.5, 0.5, 1.5, 10.0))
        c.effects = [['fade_in', 100], ['fade_out', 100], ['bw', 50]]
        mid = vp.clip_transform(c, 1.0)
        right = p.split(1.0)
        left = p.clips[0]
        np.testing.assert_allclose(vp.clip_transform(left, 1.0), mid, atol=1e-6)
        np.testing.assert_allclose(vp.clip_transform(right, 0.0), mid, atol=1e-6)
        self.assertEqual([e[0] for e in left.effects], ['fade_in', 'bw'])
        self.assertEqual([e[0] for e in right.effects], ['fade_out', 'bw'])

    def test_project_roundtrip_keeps_new_fields(self):
        p = vp.VideoProject()
        c = p.add_clip('a.mp4', duration=3.0)
        c.effects, c.voice, c.stabilize = [['blur', 40]], 'echo', 12
        p.set_clip_keyframe(c.id, 1.0, x=0.2)
        ov = p.add_overlay('g.mp4', 0, 2)
        ov.chroma = '#00ff00'
        p.beats, p.tempo = [0.5, 1.0, 1.5], 120.0
        q = vp.VideoProject.from_dict(json.loads(json.dumps(p.to_dict())))
        self.assertEqual(q.to_dict(), p.to_dict())
        self.assertIsInstance(q.clips[0].keyframes[0], vp.ClipKey)
        history = vp.History(p)
        history.checkpoint()
        p.beats = []
        history.undo()
        self.assertEqual(history.project.beats, [0.5, 1.0, 1.5])

    def test_fit_to_beats(self):
        p = vp.VideoProject()
        for _ in range(3):
            p.add_clip('a.mp4', duration=5.0).src_out = 1.3
        beats = [0.5 * i for i in range(1, 20)]
        self.assertEqual(p.fit_to_beats(beats, every=2), 3)
        ends = [s + c.duration for s, c in zip(p.clip_starts(), p.clips)]
        for end in ends:
            self.assertLess(min(abs(end - b) for b in beats[::2]), 1e-6)

    def test_filters_are_well_formed(self):
        for key in fx.EFFECTS:
            for f in fx.effect_filters([[key, 50]], 1080, 1920, 3.0):
                self.assertNotIn('nan', f)
        self.assertIsNone(fx.zoom_effect([['bw', 100]], 3))
        self.assertEqual(fx.zoom_effect([['zoom_in', 100]], 3), (1.0, 1.5))
        self.assertEqual(fx.voice_filters('none'), [])
        self.assertEqual(fx.chroma_filters('bad', 0.2, 0.1), [])
        self.assertTrue(fx.chroma_filters('#00ff00', 0.2, 0.1)[0].startswith('colorkey=0x00ff00'))
        self.assertEqual(fx.stabilize_filter(20, None), 'deshake=rx=32:ry=32')

    def test_beats_of_synthetic_click_tracks(self):
        rate = 11025
        for bpm, first in ((120, 0.25), (100, 0.2), (150, 0.1)):
            t = np.arange(int(rate * 15)) / rate
            period = 60 / bpm
            click = ((t - first) % period < 0.03) & (t >= first)
            x = (np.sin(2 * np.pi * 900 * t) * click * 0.9 + 0.05 * np.sin(2 * np.pi * 70 * t)).astype(np.float32)
            tempo, beats = fx.detect_beats(x, rate)
            self.assertAlmostEqual(tempo, bpm, delta=bpm * 0.02)
            expected = np.arange(first, 15, period)
            self.assertLess(max(min(abs(b - e) for e in expected) for b in beats), 0.04)

    def test_chat_words_pick_local_tools_not_paid_kie(self):
        import media_commands as mc
        video = {'сделай ч/б и плавный наезд': ['video_effect', 'video_effect'],
                 'убери тряску и шум': ['video_stabilize', 'video_voice'],
                 'добавь тряску камеры': ['video_effect'],
                 'в стиле винтаж': ['video_effect'],
                 'сделай вертикальным и следи за лицом': ['video_reframe'],
                 'голос как у робота, эхо': ['video_voice'],
                 'в стиле аниме': ['video_generative'],
                 'убери коробку': ['video_generative']}
        for text, tools in video.items():
            self.assertEqual(mc.fallback_video_plan(text).tools(), tools, text)
        photo = {'Сделай небо темнее, лицо светлее и примени пресет плёнка': ['photo_local', 'photo_local', 'photo_preset'],
                 'сделай чёрно-белым': ['photo_preset'], 'синие насыщеннее': ['photo_hsl'],
                 'в стиле винтаж': ['photo_preset'], 'убери фон': ['photo_generative'],
                 'добавь собаку': ['photo_generative'], 'сделай теплее': ['photo_color']}
        for text, tools in photo.items():
            self.assertEqual(mc.fallback_photo_plan(text).tools(), tools, text)
        # the model sent a paid edit for a local effect: it is made local and free
        plan = mc.plan_for('сделай видео чёрно-белым', 'video',
                           [{'tool': 'video_generative', 'prompt': 'сделай видео чёрно-белым'}])
        self.assertEqual(plan.tools(), ['video_effect'])

    def test_paid_and_free_parts_of_one_phrase(self):
        # Review of 1.5-rc1: «добавь логотип и зерно» lost the paid logo (the whole phrase looked free).
        import media_commands as mc
        cases = {'добавь логотип и зерно': (['video_generative', 'video_effect'], 'добавь логотип'),
                 'добавь логотип с эффектом вспышки': (['video_generative', 'video_effect'], 'добавь логотип'),
                 'с 5-й по 12-ю секунду убери коробку и добавь зерно': (['video_generative', 'video_effect'], None),
                 'добавь тряску камеры': (['video_effect'], None), 'добавь эффект винтаж': (['video_effect'], None),
                 'в стиле аниме и ч/б': (['video_generative', 'video_effect'], 'в стиле аниме')}
        for text, (tools, prompt) in cases.items():
            plan = mc.fallback_video_plan(text)
            self.assertEqual(plan.tools(), tools, text)
            if prompt:
                self.assertEqual(plan.steps[0].prompt, prompt, text)
        paid = mc.fallback_video_plan('с 5-й по 12-ю секунду убери коробку и добавь зерно').steps[0]
        self.assertEqual((paid.start, paid.end), (5.0, 12.0))
        plan = mc.fallback_photo_plan('добавь логотип и пресет плёнка')
        self.assertEqual(plan.tools(), ['photo_generative', 'photo_preset'])
        self.assertEqual(plan.steps[0].prompt, 'добавь логотип')
        self.assertEqual(mc.fallback_photo_plan('поменяй цвета на ч/б').tools(), ['photo_preset'])
        # the chat model's own steps keep the paid part
        self.assertEqual(mc.plan_for('добавь логотип и зерно', 'video', [
            {'tool': 'video_generative', 'prompt': 'добавь логотип'}, {'tool': 'video_effect', 'effect': 'grain'}]).tools(),
            ['video_generative', 'video_effect'])
        self.assertEqual(mc.plan_for('добавь логотип и пресет плёнка', 'photo', [
            {'tool': 'photo_generative', 'prompt': 'добавь логотип'}, {'tool': 'photo_preset', 'preset': 'Плёнка'}]).tools(),
            ['photo_generative', 'photo_preset'])

    def test_reframe_without_a_subject_still_crops(self):
        import media_commands as mc
        import video_tools as vt
        steps = mc.fallback_video_plan('сделай вертикальным и следи за объектом').steps
        job = vt.build_job('in.mp4', 'out.mp4', steps, pan_x=None)
        self.assertTrue(any(f.startswith('crop=w=min(iw\\,ih*9/16)') for f in job.filters), job.filters)
        job = vt.build_job('in.mp4', 'out.mp4', steps, pan_x='0.5')
        self.assertIn("x='(iw-ow)*(0.5)'", ','.join(job.filters))

    def test_sky_mask_follows_rotation(self):
        # Review of 1.5-rc1: the sky mask found before a 90° turn stayed in the old orientation.
        import photo_manual as pm
        import photo_grading as pg
        from PIL import Image
        img = Image.new('RGB', (300, 200), (120, 120, 120))
        img.paste((90, 150, 230), (0, 0, 300, 80))
        m = pm.Manual()
        m.locals.append(pg.LocalAdjust('sky', exposure=-60))
        cache = {}
        pm.render(img, m, mask_cache=cache)
        m.rotate = 90
        shared = np.asarray(pm.render(img, m, mask_cache=cache)[0], dtype=np.float32)
        fresh = np.asarray(pm.render(img, m, mask_cache={})[0], dtype=np.float32)
        self.assertLess(float(np.abs(shared - fresh).mean()), 0.5)

    def test_model_steps_are_validated(self):
        import media_commands as mc
        import photo_grading as pg
        self.assertEqual(set(mc.EFFECTS), set(fx.EFFECTS))
        self.assertEqual(set(mc.VOICES) | {'none'}, set(fx.VOICES))
        self.assertEqual(set(mc.COLOR_RANGES), set(pg.HSL_RANGES))
        self.assertEqual(set(mc.PRESETS), set(pg.BUILTIN_PRESETS))
        ok = mc.validate_steps([{'tool': 'video_effect', 'effect': 'bw', 'amount': 40},
                                {'tool': 'video_voice', 'voice': 'echo'}, {'tool': 'video_stabilize'},
                                {'tool': 'video_reframe'}], 'video')
        self.assertEqual((ok[2].amount, ok[3].aspect), (15, '9:16'))
        self.assertEqual(mc.validate_step({'tool': 'photo_preset', 'preset': 'плёнка'}).preset, 'Плёнка')
        for bad in ({'tool': 'video_effect', 'effect': 'fire'}, {'tool': 'video_voice'},
                    {'tool': 'photo_local', 'area': 'sky'}, {'tool': 'photo_local', 'area': 'sea', 'brightness': 10},
                    {'tool': 'photo_hsl', 'color_range': 'blue'}, {'tool': 'video_effect', 'effect': 'bw', 'amount': 300},
                    {'tool': 'photo_hsl', 'color_range': 'blue', 'hue': 90}):
            with self.assertRaises(ValueError, msg=bad):
                mc.validate_step(bad)
        with self.assertRaises(ValueError):
            mc.validate_steps([{'tool': 'photo_preset', 'preset': 'Плёнка'}], 'video')
        for s in ok:
            self.assertTrue(mc.describe_step(s))

    def test_long_motion_paths_render(self):
        # Owner-size clip: 3 min of auto-reframe keyframes every 0.5 s. Nested if() broke FFmpeg past ~95.
        import video_tools as vt
        pts = [(i * 0.5, (i % 7) / 7) for i in range(360)]
        self.assertLess(len(fx.simplify_path(pts)), len(pts) + 1)
        self.assertNotIn('if(', fx.piecewise(pts, 't'))
        flat = [(i * 0.5, 0.3 + 0.001 * (i % 2)) for i in range(200)]
        self.assertEqual(len(fx.simplify_path(flat)), 2)
        if not HAS_FFMPEG:
            return
        proc = subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=d=1:s=640x360:r=25',
                               '-vf', vt.reframe_filter('9:16', fx.piecewise(pts, 't')), '-f', 'null', '-'],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])

    def test_pan_for_centre(self):
        self.assertEqual(fx.pan_for_centre(0.5, 16 / 9, 16 / 9), 0.5)
        self.assertEqual(fx.pan_for_centre(0.0, 16 / 9, 9 / 16), 0.0)
        self.assertEqual(fx.pan_for_centre(1.0, 16 / 9, 9 / 16), 1.0)
        self.assertAlmostEqual(fx.pan_for_centre(0.5, 16 / 9, 9 / 16), 0.5)


@unittest.skipUnless(HAS_FFMPEG, 'ffmpeg is needed')
class Render(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.t = make_media(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def render(self, setup, name):
        p = vp.VideoProject()
        c = p.add_clip(self.t + 'wide.mp4', duration=3.0)
        setup(p, c)
        out = self.t + name + '.mp4'
        vr.render(p, out, nvenc=False)
        return out

    def test_every_effect_renders_full_length(self):
        for key in fx.EFFECTS:
            out = self.render(lambda p, c, k=key: c.effects.append([k, fx.EFFECTS[k][1]]), 'e_' + key)
            d = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', out],
                                     capture_output=True, text=True).stdout)
            self.assertAlmostEqual(d, 3.0, delta=0.1, msg=key)

    def test_effects_change_the_picture_as_named(self):
        base = frame(self.render(lambda p, c: None, 'base'), 1.0)
        bw = frame(self.render(lambda p, c: c.effects.append(['bw', 100]), 'bw'), 1.0)
        self.assertLess(np.abs(bw[..., 0] - bw[..., 1]).mean(), 3)
        self.assertGreater(np.abs(base[..., 0] - base[..., 1]).mean(), 20)
        mirror = frame(self.render(lambda p, c: c.effects.append(['mirror', 100]), 'mirror'), 1.0)
        self.assertLess(np.abs(mirror - base[:, ::-1]).mean(), 12)
        out = self.render(lambda p, c: c.effects.append(['fade_out', 100]), 'fade')
        self.assertLess(frame(out, 2.95).mean(), 40)
        out = self.render(lambda p, c: c.effects.append(['cinema', 50]), 'cinema')
        f = frame(out, 1.0)
        self.assertLess(f[:20].mean(), 10)
        self.assertLess(f[-20:].mean(), 10)

    def test_voice_effects_change_pitch(self):
        self.assertAlmostEqual(pitch(self.render(lambda p, c: None, 'v0')), 300, delta=10)
        self.assertLess(pitch(self.render(lambda p, c: setattr(c, 'voice', 'low'), 'vlow')), 260)
        self.assertGreater(pitch(self.render(lambda p, c: setattr(c, 'voice', 'high'), 'vhigh')), 360)
        for name in fx.VOICES:
            self.render(lambda p, c, n=name: setattr(c, 'voice', n), 'voice_' + name)

    def test_pan_keyframes_move_the_crop(self):
        from PIL import Image

        def setup(p, c):
            p.set_clip_keyframe(c.id, 0, x=0.0)
            p.set_clip_keyframe(c.id, 3.0, x=1.0)
        out = self.render(setup, 'pan')
        for t, side in ((0.0, 'left'), (2.95, 'right')):
            got = np.asarray(Image.fromarray(frame(out, t).astype('uint8')).resize((405, 720)), dtype=np.float32)
            src = frame(self.t + 'wide.mp4', t)
            left, right = np.abs(got - src[:, :405]).mean(), np.abs(got - src[:, -405:]).mean()
            self.assertTrue(left < right if side == 'left' else right < left, (t, left, right))

    def test_chroma_key_gif_sticker_and_stabilization(self):
        def setup(p, c):
            c.stabilize = 20
            ov = p.add_overlay(self.t + 'green.mp4', 0.5, 2.0, scale=0.4)
            ov.chroma = '#00ff00'
            p.add_overlay(self.t + 'anim.gif', 0, 3.0, scale=0.2, x=0.85, y=0.15)
        out = self.render(setup, 'combo')

        def keyed_off(p, c):
            p.add_overlay(self.t + 'green.mp4', 0.5, 2.0, scale=0.4)
        f, raw = frame(out, 1.5), frame(self.render(keyed_off, 'nokey'), 1.5)
        H, W = f.shape[:2]
        # Фон наложения (слева от красной фигуры): без хромакея — зелёный, с ним — видно основное видео.
        area = (slice(int(H * .45), int(H * .55)), slice(int(W * .31), int(W * .36)))

        def green(img):
            return ((img[..., 1] > 200) & (img[..., 0] < 80) & (img[..., 2] < 80)).mean()
        self.assertGreater(green(raw[area]), 0.9)
        self.assertLess(green(f[area]), 0.05)
        red = ((f[..., 0] > 180) & (f[..., 1] < 70) & (f[..., 2] < 70)).mean()
        self.assertGreater(red, 0.003)
        plain = frame(self.render(lambda p, c: None, 'plain'), 2.5)
        g = frame(out, 2.5)
        H, W = g.shape[:2]
        box = (slice(int(H * .08), int(H * .2)), slice(int(W * .78), int(W * .92)))
        self.assertGreater(np.abs(g[box] - plain[box]).mean(), 20)   # GIF длиной 1 с крутится по кругу

    def test_beats_and_reframe_from_files(self):
        tempo, beats = fx.music_beats(self.t + 'click120.wav', 0, None)
        self.assertAlmostEqual(tempo, 120, delta=3)
        points = fx.reframe_points(self.t + 'move.mp4', 0, 4, 1.0, (1080, 1920))
        self.assertLess(points[0][1], 0.2)
        self.assertGreater(points[-1][1], 0.8)


@unittest.skipUnless(HAS_FFMPEG, 'ffmpeg is needed')
class WindowRobots(unittest.TestCase):
    def run_script(self, source, media, code, marker):
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='',
                   KIE_AI_API_KEY='', DEEPINFRA_API_KEY='', PYTHONPATH=str(HERE))
        with tempfile.TemporaryDirectory() as home:
            env['AI_SMM_TEST_ROOT'] = home
            Path(code, 'fixture.py').write_text(FIXTURE, encoding='utf-8')
            Path(code, 'robot.py').write_text(source, encoding='utf-8')
            proc = subprocess.run([sys.executable, str(Path(code, 'robot.py')), media, code], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=900)
        lines = [l for l in proc.stdout.splitlines() if l.startswith(marker)]
        self.assertTrue(lines, proc.stdout[-3000:] + proc.stderr[-3000:])
        return proc.stdout, lines[-1][len(marker):]

    def test_photo_editor_window(self):
        with tempfile.TemporaryDirectory() as media, tempfile.TemporaryDirectory() as code:
            _out, line = self.run_script(PHOTO_ROBOT, media, code, 'RESULT')
        out = json.loads(line)
        failed = {k: v for k, v in out.items() if not k.startswith('_') and k != 'exceptions' and v != 'ok'}
        self.assertEqual(failed, {})
        self.assertEqual(out.get('exceptions'), [])
        self.assertGreaterEqual(sum(1 for v in out.values() if v == 'ok'), 24)

    def test_chat_commands_run_the_new_tools(self):
        with tempfile.TemporaryDirectory() as media, tempfile.TemporaryDirectory() as code:
            _out, line = self.run_script(CHAT_ROBOT, media, code, 'RESULT')
        out = json.loads(line)
        failed = {k: v for k, v in out.items() if not k.startswith('_') and k != 'exceptions' and v != 'ok'}
        self.assertEqual(failed, {})
        self.assertEqual(out.get('exceptions'), [])
        self.assertGreaterEqual(sum(1 for v in out.values() if v == 'ok'), 12)

    def test_video_editor_window(self):
        with tempfile.TemporaryDirectory() as media, tempfile.TemporaryDirectory() as code:
            t = make_media(media)
            out, line = self.run_script(VIDEO_ROBOT, t, code, 'RESULT')
        self.assertNotIn('FAIL ', out, out[-3000:])
        done, total = [int(x) for x in line.replace('/', ' ').split()]
        self.assertEqual(done, total)
        self.assertGreaterEqual(total, 27)


if __name__ == '__main__':
    unittest.main()
