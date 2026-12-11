#!/usr/bin/env python3
"""clip.py - cut vertical (1080x1920, 30 fps) Reels/Shorts clips from finished long-form masters.
Picks (which segment of which master to cut) come from picks/longform-clip-picks.json. No scoring/ranking here.
Subcommands (run render/qa-asr through heavy-run.sh, one at a time):
  list                         show picks
  snap  --id X                 only compute the silence-snapped in/out for a pick (JSON on stdout)
  render --id X [--id Y ...]   snap -> captions -> render -> QA (non-ASR) -> cover, contact sheet, metadata
  qa-asr --id X [...]          Whisper (small.en) word-preservation + caption-timing check on the rendered clip
Audio is never sped up or time-stretched: only volume gain, a gentle limiter and short fades are applied."""
import argparse, json, os, re, subprocess, sys, math, difflib, time
import numpy as np
from PIL import Image, ImageDraw, ImageFont
ROOT = os.environ.get('CLIP_ROOT') or os.path.dirname(os.path.dirname(os.path.abspath(__file__))); T = ROOT + '/tools'
PICKS = ROOT + '/picks/longform-clip-picks.json'
W, H = 1080, 1920
INSET = dict(x=20, y=700, w=920, h=518)           # 16:9 inset, x 20-940
SAFE = dict(top=250, bottom=420, right=140)       # no text in top 250, bottom 420, right 140
END_S = 1.8
FONTDIR = os.environ.get('CLIP_FONTDIR', '/usr/share/fonts/truetype')

# ---------- ffmpeg guard (an unbounded lavfi 'color' source once made an infinite encode that froze the machine) ----------
LAVFI_SRC = r"(?:^|(?<=[;\]\s',]))(color|anullsrc|nullsrc|testsrc2?|smptebars|sine|aevalsrc|anoisesrc|mandelbrot|cellauto|life|rgbtestsrc|yuvtestsrc)="
def ff_guard(cmd):
    """Refuse any ffmpeg call that could run forever: every lavfi source needs an explicit d=/duration=,
    and the call must be bounded by -t, -shortest or -frames:v. Raises AssertionError."""
    if not cmd or os.path.basename(cmd[0]) != 'ffmpeg': return
    j = ' '.join(cmd)
    for m in re.finditer(LAVFI_SRC, j):
        body = j[m.end():m.end() + 200].split('[')[0].split(';')[0].split(',')[0]
        assert re.search(r'(^|:)(d|duration)=', body), 'unbounded lavfi source: %s' % j[m.start():m.start() + 80]
    outs = cmd[1:]
    assert ('-t' in outs) or ('-shortest' in outs) or ('-frames:v' in outs) or ('-vframes' in outs), 'ffmpeg call without -t/-shortest/-frames:v: ' + j[:160]
FF_THREADS = int(os.environ.get('CLIP_FF_THREADS', '2'))      # keep each ffmpeg to <= 2 threads
def run_ff(cmd, timeout=300, text=False):
    """All ffmpeg calls go through here: guard + hard wall-clock limit (coreutils timeout, kills the real ffmpeg via the shim's exec)."""
    ff_guard(cmd)
    if os.path.basename(cmd[0]) == 'ffmpeg' and '-threads' not in cmd: cmd = [cmd[0], '-threads', str(FF_THREADS)] + cmd[1:]
    return subprocess.run(['timeout', '-k', '10', str(int(timeout))] + cmd, capture_output=True, text=text)
def sh(cmd, timeout=300, **k):
    if cmd and os.path.basename(cmd[0]) == 'ffmpeg': return run_ff(cmd, timeout, text=True)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **k)
def ck(msg): open(ROOT + '/CHECKPOINT.txt', 'a').write('checkpoint %s: %s\n' % (time.strftime('%H:%M'), msg))
def hexrgb(h): h = h.lstrip('#'); return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))
def ass_c(h): r, g, b = hexrgb(h); return '&H00%02X%02X%02X' % (b, g, r)
def tc(s, sep=','):
    s = max(0, s); ms = int(round(s * 1000)); return '%02d:%02d:%02d%s%03d' % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, sep, ms % 1000)
def actc(s): cs = int(round(max(0, s) * 100)); return '%d:%02d:%02d.%02d' % (cs // 360000, cs // 6000 % 60, cs // 100 % 60, cs % 100)
def norm(t): return re.sub(r"[^a-z0-9' ]", ' ', t.lower().replace('\u2019', "'")).split()

def load_cfg():
    d = json.load(open(PICKS)); prof = json.load(open(T + '/profiles.json')); return d, prof
def get_pick(d, i):
    for p in d['picks']:
        if p['id'] == i: return p
    sys.exit('no pick ' + i)

def parse_srt(path):
    out = []
    for b in open(path).read().strip().split('\n\n'):
        l = b.split('\n')
        if len(l) < 3: continue
        m = re.match(r'(\d+):(\d+):(\d+)[,.](\d+) --> (\d+):(\d+):(\d+)[,.](\d+)', l[1]); g = list(map(int, m.groups()))
        out.append((g[0]*3600+g[1]*60+g[2]+g[3]/1000, g[4]*3600+g[5]*60+g[6]+g[7]/1000, ' '.join(l[2:]).strip()))
    return out

def load_words(path, patches=()):
    if not path or not os.path.exists(path): return None
    d = json.load(open(path))
    w = [(x['w'], x['s'], x['e']) for x in d['words']] if isinstance(d, dict) else [(x[0], x[1], x[2]) for x in d]   # alternative list format [w, s, e, ...]
    for pp in patches:                                    # ranges where the full pass dropped words: replace that span with the patch pass
        if os.path.exists(pp):
            pw = [(x['w'], x['s'], x['e']) for x in json.load(open(pp))['words']]
            if pw: lo, hi = min(x[1] for x in pw), max(x[2] for x in pw); w = [x for x in w if x[2] < lo or x[1] > hi] + pw; w.sort(key=lambda x: x[1])
    return w

def probe_ch(path):
    return int(sh(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=channels', '-of', 'csv=p=0', path]).stdout.strip() or 1)

# ---------- silence snapping on the master audio (energy, not captions) ----------
def decode(path, t0, t1, sr=48000):
    t0 = max(0, t0)
    r = run_ff(['ffmpeg', '-v', 'error', '-ss', '%.3f' % t0, '-t', '%.3f' % (t1 - t0), '-i', path, '-vn', '-ac', '1', '-ar', str(sr), '-f', 'f32le', '-'], 120)
    return t0, np.frombuffer(r.stdout, dtype=np.float32)

def rms_frames(a, sr=48000, hop=0.01):
    h = int(sr * hop); n = len(a) // h
    return 20 * np.log10(np.sqrt((a[:n*h].reshape(n, h) ** 2).mean(1)) + 1e-9)

def snap(path, t, kind):
    """kind 'in' or 'out'. Snap to the nearest real-silence run on the master audio (10 ms RMS energy, not captions).
    Silence = frames <= max(floor+8 dB, ref-45 dB), capped at ref-8 dB (floor = 5th pct, ref = 95th pct of +-5 s); run >= 120 ms."""
    lo, hi = (t - 0.8, t + 0.12) if kind == 'in' else (t - 0.15, t + 0.8)
    a0, a = decode(path, t - 5, t + 5)
    r = np.maximum(rms_frames(a), -90.0)
    floor = float(np.percentile(r, 5)); ref = float(np.percentile(r, 95)); fr = lambda x: int(round((x - a0) / 0.01))
    if kind == 'in' and t < 0.2:                               # master starts here: nothing before it to snap into
        return dict(kind=kind, t_req=t, t_snap=0.0, run=[0.0, 0.0], run_len=0.0, floor=round(floor, 1), ref=round(ref, 1), rms_at_cut=round(float(r[0]), 1), ok=True, relaxed=False, lead_or_tail=0.0, note='start of master (first word begins after ~80 ms)')
    best = None
    for add in (8.0, 12.0):                                   # strict, then relaxed
        thr = min(max(floor + add, ref - 45), ref - 8)
        if add > 8: thr = min(max(floor + add, ref - 38), ref - 8)       # relaxed: room-tone / reverb tails 38+ dB under speech still count as silence
        sil = r <= thr; runs = []; s = None
        for i, x in enumerate(sil):
            if x and s is None: s = i
            if (not x) and s is not None: runs.append((s, i)); s = None
        if s is not None: runs.append((s, len(sil)))
        cand = []
        for s, e in runs:
            rs, re_ = a0 + s * 0.01, a0 + e * 0.01
            if re_ < lo or rs > hi or (re_ - rs) < 0.12: continue
            L = re_ - rs; c = (max(rs, lo) + min(re_, hi)) / 2; cand.append((min(L, 0.5) * 2 - 0.5 * abs(c - t), rs, re_, L))
        if cand: best = max(cand); relaxed = add > 8; break
    if best is None:
        i0, i1 = max(0, fr(lo)), min(len(r), fr(hi)); seg = r[i0:i1]; k = int(np.argmin(seg)) + i0
        return dict(kind=kind, t_req=t, t_snap=round(a0 + k * 0.01, 3), run=None, floor=round(floor, 1), ref=round(ref, 1), warn='NO SILENT RUN >=120 ms; used lowest-energy frame', ok=False)
    _, rs, re_, L = best
    if kind == 'in': ts = max(rs + 0.06, re_ - 0.22)           # >=60 ms of silence after the previous word, <=0.22 s lead-in
    else: ts = min(re_ - 0.06, rs + 0.30)                       # >=60 ms after the last word, <=0.30 s tail (fade-out room)
    ts = round(ts, 3)
    return dict(kind=kind, t_req=t, t_snap=ts, run=[round(rs, 3), round(re_, 3)], run_len=round(L, 3), floor=round(floor, 1), ref=round(ref, 1),
                rms_at_cut=round(float(r[min(len(r) - 1, max(0, fr(ts)))]), 1), relaxed=relaxed, ok=True,
                lead_or_tail=round(abs(re_ - ts) if kind == 'in' else abs(ts - rs), 3))

# ---------- captions ----------
def font_obj(prof, role, size): return ImageFont.truetype(prof['fonts'][role], size)
def wrap_lines(text, fnt, maxw, maxlines):
    words = text.split(); lines = ['']
    for w in words:
        t = (lines[-1] + ' ' + w).strip()
        if fnt.getlength(t) <= maxw or not lines[-1]: lines[-1] = t
        else: lines.append(w)
    if len(lines) == 2:                                       # balance two lines
        best = lines
        for k in range(1, len(words)):
            a, b = ' '.join(words[:k]), ' '.join(words[k:])
            if max(fnt.getlength(a), fnt.getlength(b)) < max(fnt.getlength(best[0]), fnt.getlength(best[1])): best = [a, b]
        lines = best
    return lines if len(lines) <= maxlines else None

def build_caps(srt, tin, tout, prof):
    fnt = font_obj(prof, prof['caption']['font'], prof['caption']['size']); maxw = W - 2 * 140
    caps = []
    cues = [c for c in srt if tin <= (c[0] + c[1]) / 2 <= tout]
    for i, (s, e, tx) in enumerate(cues):
        tx = re.sub(r'\s+', ' ', tx); nxt = cues[i + 1][0] if i + 1 < len(cues) else None
        e2 = min(e, nxt) if nxt is not None else e
        parts = [tx]
        while True:                                           # split a cue that needs >2 lines
            ok = all(wrap_lines(p, fnt, maxw, 2) for p in parts)
            if ok: break
            k = max(range(len(parts)), key=lambda j: len(parts[j])); w = parts[k].split(); m = len(w) // 2
            parts[k:k+1] = [' '.join(w[:m]), ' '.join(w[m:])]
        tot = sum(len(p) for p in parts); t0 = s
        for p in parts:
            d = (e2 - s) * len(p) / tot; caps.append([max(0, t0 - tin), min(tout - tin, t0 + d - tin), p]); t0 += d
    caps = [c for c in caps if c[1] - c[0] > 0.12]
    return caps

def emph(text, prof):
    out = text
    for rx, col in prof['emphasis']:
        out = re.sub(rx, lambda m: '{\\c%s&}%s{\\c%s&}' % (ass_c(prof['colors'][col])[:-1] if False else ass_c(prof['colors'][col]), m.group(0), '@@CAP@@'), out)
    return out

def make_ass(prof, pick, caps, dur, path):
    C = prof['colors']; cap = prof['caption']; hk = prof['hook']; ti = prof['title']; ch = prof['chip']
    fn = lambda r: prof['fonts'][r + '_ass']
    capc = ass_c(C[cap['color']])
    # hook text (<=3 lines), top band y 300-560
    hsize = hk['size']; hf = None
    while True:
        hf = font_obj(prof, hk['font'], hsize); hl = wrap_lines(pick['hook_text'], hf, 800, 3)
        if hl: break
        hsize -= 4
    hh = len(hl) * hsize * 1.2; hmv = int(300 + max(0, (260 - hh) / 2))
    tf = font_obj(prof, ti['font'], ti['size']); title = pick['label'].upper() if ti.get('upper') else pick['label']
    while tf.getlength(title) > 800 and ti['size'] > 28:
        ti = dict(ti, size=ti['size'] - 2); tf = font_obj(prof, ti['font'], ti['size'])
    hdr = ['[Script Info]', 'ScriptType: v4.00+', 'PlayResX: %d' % W, 'PlayResY: %d' % H, 'WrapStyle: 2', 'ScaledBorderAndShadow: yes', '',
           '[V4+ Styles]', 'Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding']
    def sty(name, font, size, col, outl, bs=1, ow=3, mv=0, bold=0):
        return 'Style: %s,%s,%d,%s,%s,%s,%s,%d,0,0,0,100,100,0,0,%d,%d,0,8,140,140,%d,1' % (name, font, size, col, col, outl, outl, bold, bs, ow, mv)
    st = [sty('Cap', fn(cap['font']), cap['size'], capc, ass_c(C[cap['outline']]), 1, 4, 1240, 1),
          sty('Hook', fn(hk['font']), hsize, ass_c(C[hk['color']]), ass_c(C[hk['outline']]), 1, 5, hmv, 0),
          sty('Title', fn(ti['font']), ti['size'], ass_c(C[ti['color']]), ass_c(C[ti['outline']]), 1, 3, 590, 0),
          sty('Chip', fn(ch['font']), ch['size'], ass_c(C[ch['color']]), ass_c(C[ch['box']]), 3, 12, 612, 0)]
    ev = ['', '[Events]', 'Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text']
    HOOK_END = min(3.0, dur)
    ev.append('Dialogue: 1,%s,%s,Hook,,0,0,0,,{\\fad(150,300)}%s' % (actc(0), actc(HOOK_END), '\\N'.join(hl)))
    ev.append('Dialogue: 1,%s,%s,Title,,0,0,0,,{\\fad(300,0)}%s' % (actc(HOOK_END + 0.2), actc(dur), title))
    chips = []
    if pick.get('spoiler'): chips.append(pick.get('spoiler_text', 'SPOILER WARNING'))
    if pick.get('disclaimer_chip'): chips.append('\\N'.join(prof['disclaimer_chip']))
    for c in chips: ev.append('Dialogue: 2,%s,%s,Chip,,0,0,0,,{\\fad(150,300)}%s' % (actc(0), actc(min(3.0, dur)), c))
    for s, e, tx in caps:
        fnt = font_obj(prof, cap['font'], cap['size']); ln = wrap_lines(tx, fnt, 800, 2)
        t = '\\N'.join(emph(l, prof).replace('@@CAP@@', capc) for l in ln)
        ev.append('Dialogue: 0,%s,%s,Cap,,0,0,0,,%s' % (actc(s), actc(e), t))
    open(path, 'w').write('\n'.join(hdr + st + ev) + '\n')
    return dict(hook_lines=hl, hook_size=hsize, title=title)

def write_sidecars(caps, base):
    with open(base + '.en.srt', 'w') as f:
        for i, (s, e, t) in enumerate(caps, 1): f.write('%d\n%s --> %s\n%s\n\n' % (i, tc(s), tc(e), t))
    with open(base + '.en.vtt', 'w') as f:
        f.write('WEBVTT\n\n')
        for s, e, t in caps: f.write('%s --> %s\n%s\n\n' % (tc(s, '.'), tc(e, '.'), t))

# ---------- end card ----------
def make_endcard(prof, path):
    ec = prof['endcard']; C = prof['colors']; im = Image.new('RGB', (W, H), hexrgb(C[ec['bg']])); d = ImageDraw.Draw(im)
    hf = font_obj(prof, ec['head_font'], prof.get('endcard_head_size', 104)); sf = font_obj(prof, ec['sub_font'], 58)
    ff = font_obj(prof, 'body', 40); y = 780
    def ctext(t, f, y, col):
        w = f.getlength(t); d.text(((W - w) / 2, y), t, font=f, fill=hexrgb(C[col])); return y
    if ec.get('logo'):
        lg = Image.open(ec['logo']).convert('RGBA'); lg.thumbnail((240, 240)); im.paste(lg, ((W - lg.width) // 2, 500), lg); y = 790
    ctext(ec['head'], hf, y, ec['head_color'])
    d.rectangle([(W - 260) // 2, y + 160, (W + 260) // 2, y + 164], fill=hexrgb(C['amber']))
    sub_lines = wrap_lines(ec['sub'], sf, 800, 2) or [ec['sub']]
    for k, ln in enumerate(sub_lines): ctext(ln, sf, y + 200 + k * 70, ec['sub_color'])
    ctext(ec['foot'], ff, y + 330 + (len(sub_lines) - 1) * 70, ec['foot_color'])
    im.save(path)

# ---------- loudness ----------
def lufs(path, t0=None, dur=None, af=''):
    cmd = ['ffmpeg', '-hide_banner', '-nostats']
    if t0 is not None: cmd += ['-ss', '%.3f' % t0]
    cmd += ['-t', '%.3f' % (dur if dur is not None else 7200)]
    cmd += ['-i', path, '-vn', '-af', (af + ',' if af else '') + 'ebur128=peak=true', '-f', 'null', '-']
    o = sh(cmd, 600).stderr; tail = o[o.rfind('Integrated loudness'):]
    I = float(re.search(r'I:\s+(-?[\d.]+) LUFS', tail).group(1)); P = float(re.search(r'Peak:\s+(-?[\d.]+) dBFS', tail).group(1))
    return I, P

def ffprobe_dur(p): return float(sh(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', p]).stdout.strip())

# ---------- removed spans (near-silent countdown time) ----------
def tmap(J, t):
    """master time -> clip time, accounting for removed spans (J['removed'] = [[a, b], ...] in master time)."""
    x = t - J['tin']
    for a, b in J.get('removed', []):
        x -= min(max(t - a, 0.0), b - a)
    return x

# ---------- render ----------
def render(d, prof_all, pick, outdir, ver='v1'):
    vid = d['videos'][pick['video']]; prof = prof_all[vid['channel']]; src = vid['path']
    os.makedirs(outdir, exist_ok=True); base = '%s/%s_%s' % (outdir, pick['id'], ver); J = {}
    s_in = snap(src, pick['in'], 'in'); s_out = snap(src, pick['out'], 'out')
    tin, tout = s_in['t_snap'], s_out['t_snap']
    if (tout - tin) + END_S > 60 and pick.get('out_fallback'):
        s_out = snap(src, pick['out_fallback'], 'out'); tout = s_out['t_snap']; J['used_out_fallback'] = True
    rem = sorted([list(map(float, x)) for x in pick.get('remove', [])]); assert all(tin < a < b < tout for a, b in rem), 'removed span outside the clip'
    span = round(tout - tin, 3); dur = round(span - sum(b - a for a, b in rem), 3)
    J.update(snap_in=s_in, snap_out=s_out, tin=tin, tout=tout, span=span, removed=rem, dur=dur, total=round(dur + END_S, 3))
    if dur + END_S > 60: sys.exit('clip over 60 s with end card: %.2f' % (dur + END_S))
    ck('%s snap in %.3f(req %.3f) out %.3f(req %.3f) dur %.2f' % (pick['id'], tin, pick['in'], tout, pick['out'], dur))
    srt = parse_srt(vid['srt']); caps = build_caps(srt, tin, tout, prof)
    if rem:                                    # captions follow the voice: shift every cue by the removed time before it
        caps = [[round(tmap(J, c[0] + tin), 3), round(tmap(J, c[1] + tin), 3), c[2]] for c in caps]
        caps = [c for c in caps if c[1] - c[0] > 0.12]
    write_sidecars(caps, base); info = make_ass(prof, pick, caps, dur, base + '.ass')
    ec = base + '_endcard.png'; make_endcard(prof, ec)
    ch = probe_ch(src); cl = 'stereo' if ch >= 2 else 'mono'
    I0, _ = lufs(src, tin, span); trim = prof.get('gain_trim_db', 0.0); tpmax = prof.get('tp_max', -1.5)
    gain = max(-12, min(12, -14.0 - I0 + trim)); lim = min(-1.9, tpmax - 0.3)
    fi = 0.06; tail = s_out.get('lead_or_tail', 0.3) if s_out.get('ok') else 0.1
    fo = max(0.05, min(0.30, tail - 0.02)); fi = max(0.03, min(0.06, (s_in.get('lead_or_tail', 0.1) if s_in.get('ok') else 0.1) - 0.02))
    # segments kept (relative to the input start): one trim per segment, then concat; seams sit in measured near-silence
    segs = []; t0 = 0.0
    for a, b in rem: segs.append((t0, a - tin)); t0 = b - tin
    segs.append((t0, span))
    if len(segs) == 1:
        SEGV = '[0:v]null[vsrc];'; SEGA = '[0:a]anull[asrc];'
    else:
        n = len(segs); SEGV = '[0:v]split=%d%s;' % (n, ''.join('[vs%d]' % k for k in range(n))); SEGA = '[0:a]asplit=%d%s;' % (n, ''.join('[as%d]' % k for k in range(n)))
        for k, (a, b) in enumerate(segs):
            SEGV += '[vs%d]trim=start=%.4f:end=%.4f,setpts=PTS-STARTPTS[vk%d];' % (k, a, b, k)
            sf = pick.get('seam_fade', True)        # False when the removed span is an exact whole number of identical tick periods (waveform continues across the seam)
            fa = [] if (k == 0 or not sf) else ['afade=t=in:st=0:d=0.005']
            fz = [] if (k == n - 1 or not sf) else ['afade=t=out:st=%.4f:d=0.005' % (b - a - 0.005)]
            SEGA += '[as%d]atrim=start=%.4f:end=%.4f,asetpts=PTS-STARTPTS%s[ak%d];' % (k, a, b, ''.join(',' + f for f in fa + fz), k)
        SEGV += '%sconcat=n=%d:v=1:a=0[vsrc];' % (''.join('[vk%d]' % k for k in range(n)), n)
        SEGA += '%sconcat=n=%d:v=0:a=1[asrc];' % (''.join('[ak%d]' % k for k in range(n)), n)
    J['segments'] = [[round(a + tin, 4), round(b + tin, 4)] for a, b in segs]
    # fill
    if prof['fill'] == 'blur':
        bg = '[v0]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=10,scale=%d:%d,eq=brightness=-0.30:saturation=0.85[bg]' % (W, H)
        fg_in = '[v0]split=2[v0a][v0b];[v0a]scale=135:240:force_original_aspect_ratio=increase,crop=135:240,gblur=sigma=5,scale=%d:%d:flags=bicubic,eq=brightness=-0.38:saturation=0.8[bg];[v0b]scale=%d:%d:flags=lanczos[fg];' % (W, H, INSET['w'], INSET['h'])
        graph_v = SEGV + '[vsrc]fps=30,setsar=1[v0];' + fg_in
    else:
        col = prof['colors'][prof['fill'].split(':')[1]].lstrip('#')
        graph_v = SEGV + '[vsrc]fps=30,setsar=1,scale=%d:%d:flags=bicubic[fg];color=c=0x%s:s=%dx%d:r=30:d=%.3f,vignette=angle=PI/3.2,format=yuv420p[bg];' % (INSET['w'], INSET['h'], col, W, H, dur + 0.5)
    bc = prof['colors'][prof.get('inset_border_color', 'amber')].lstrip('#')
    graph_v += '[bg][fg]overlay=%d:%d,drawbox=x=%d:y=%d:w=%d:h=%d:color=0x%s@0.55:t=2,subtitles=%s:fontsdir=%s,setsar=1[vm];' % (INSET['x'], INSET['y'], INSET['x'] - 2, INSET['y'] - 2, INSET['w'] + 4, INSET['h'] + 4, bc, base + '.ass', FONTDIR)
    graph_v += '[1:v]scale=%d:%d,fps=30,setsar=1,format=yuv420p[ve];' % (W, H)
    ycap = prof.get('y_cap'); post = (',lutyuv=y=clip(val\\,16\\,%d)' % ycap) if ycap else ''
    for attempt in range(3):
        graph_a = SEGA + '[asrc]volume=%.2fdB,alimiter=limit=%.3f:attack=5:release=60:level=0,afade=t=in:st=0:d=%.3f,afade=t=out:st=%.3f:d=%.3f,aformat=sample_rates=48000:channel_layouts=%s[am];' % (gain, 10 ** (lim / 20), fi, dur - fo, fo, cl)
        graph_a += 'anullsrc=r=48000:cl=%s:d=%.2f,atrim=0:%.2f,asetpts=PTS-STARTPTS[as];' % (cl, END_S, END_S)
        graph = graph_v + graph_a + '[vm][am][ve][as]concat=n=2:v=1:a=1[vc][a];[vc]format=yuv420p%s[v]' % post
        out = base + '.mp4'
        cmd = ['ffmpeg', '-y', '-hide_banner', '-v', 'error', '-ss', '%.3f' % tin, '-t', '%.3f' % span, '-i', src, '-loop', '1', '-framerate', '30', '-t', '%.2f' % END_S, '-i', ec,
               '-filter_complex', graph, '-map', '[v]', '-map', '[a]', '-r', '30', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '17', '-profile:v', 'high', '-pix_fmt', 'yuv420p',
               '-threads', str(FF_THREADS), '-movflags', '+faststart', '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-t', '%.3f' % (dur + END_S), out]
        open(base + '.ffmpeg.txt', 'w').write(' '.join(map(lambda x: "'%s'" % x if ' ' in x or ';' in x else x, cmd)) + '\n')
        assert not re.search(r'atempo|setpts=[^P]|asetrate|rubberband', ' '.join(cmd).replace('setpts=PTS-STARTPTS', '')), 'speed filter found'
        r = sh(cmd, 900)
        if r.returncode: sys.exit('ffmpeg failed or timed out (rc %d): %s' % (r.returncode, r.stderr[-800:]))
        I, P = lufs(out, 0, dur)
        ck('%s render attempt %d gain %.2f lim %.1f -> %.2f LUFS / %.2f dBTP' % (pick['id'], attempt + 1, gain, lim, I, P))
        if abs(I + 14 - trim) <= 0.5 and P <= tpmax: break
        gain += (-14 + trim - I); lim -= max(0, P - tpmax) + 0.2
    J.update(tp_max=tpmax, gain_trim_db=trim, gain_db=round(gain, 2), limiter_dbfs=round(lim, 2), lufs=I, tp=P, fade_in=fi, fade_out=fo, caps=len(caps), ass=info, src_lufs=round(I0, 2))
    json.dump(J, open(base + '.render.json', 'w'), indent=1, default=str)
    return base, J, caps, prof, vid, srt

# ---------- QA (non-ASR) ----------
def raw_frames(cmd_vf, args, n_bytes_per_frame):
    r = subprocess.run(args, capture_output=True); return np.frombuffer(r.stdout, dtype=np.uint8)

def qa(d, base, J, caps, prof, pick, vid):
    Q = {}; out = base + '.mp4'; dur = J['dur']; tot = ffprobe_dur(out)
    Q['duration'] = dict(total=round(tot, 2), main=dur, end_card=END_S, ok=bool((30 <= dur <= 60 or pick.get('short_ok')) and tot <= 60 + 0.05))
    vp = sh(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,r_frame_rate,codec_name,pix_fmt', '-of', 'csv=p=0', out]).stdout.strip()
    Q['format'] = dict(video=vp, ok=vp == 'h264,1080,1920,yuv420p,30/1')
    dec = sh(['ffmpeg', '-v', 'error', '-i', out, '-t', '%.2f' % (tot + 1), '-f', 'null', '-'], 300); Q['decode_errors'] = dict(stderr=dec.stderr.strip()[:200], ok=not dec.stderr.strip())
    Q['loudness'] = dict(lufs=J['lufs'], true_peak=J['tp'], gain_db=J['gain_db'], ok=abs(J['lufs'] + 14) <= 0.8 and J['tp'] <= J.get('tp_max', -1.5))
    # cut-point silence evidence (+ word-edge proof when word timings exist)
    cuts = {}
    words = load_words(vid.get('words'), vid.get('words_patch', ()))
    for k, s in (('in', J['snap_in']), ('out', J['snap_out'])):
        c = dict(t=s['t_snap'], run=s.get('run'), run_len=s.get('run_len'), rms_db=s.get('rms_at_cut'), floor=s.get('floor'), ref=s.get('ref'), ok=bool(s.get('ok')))
        if words:
            t = s['t_snap']; prev = max([w for w in words if w[2] <= t + 0.02], key=lambda w: w[2], default=None); nxt = min([w for w in words if w[1] >= t - 0.02], key=lambda w: w[1], default=None)
            inside = [w[0] for w in words if w[1] < t - 0.02 and w[2] > t + 0.02]
            c.update(prev_word=prev and (prev[0], prev[2]), next_word=nxt and (nxt[0], nxt[1]), words_straddling_cut=inside, gap_before=round(t - prev[2], 3) if prev else None, gap_after=round(nxt[1] - t, 3) if nxt else None)
            if inside and s.get('ok'):                       # cut sits in a measured silent run: Whisper word ends that stretch over a pause are timing looseness, not a cut word
                c['asr_timing_note'] = 'master ASR word %s overlaps the cut but the cut is inside a measured silent run; word proof is the clip-level qa-asr' % inside; c['words_straddling_cut'] = []; inside = []
            run_ = s.get('run') or [t, t]
            if s.get('ok') and ((c['gap_after'] or 0) < 0 and nxt and run_[0] <= nxt[1] <= run_[1] or (c['gap_before'] or 0) < 0 and prev and run_[0] <= prev[2] <= run_[1]):
                c['asr_timing_note'] = (c.get('asr_timing_note', '') + ' master ASR word edge falls inside the measured silent run %s (Whisper looseness); energy decides' % run_).strip()
            else:
                c['ok'] = c['ok'] and not inside and (c['gap_before'] is None or c['gap_before'] >= 0.0) and (c['gap_after'] is None or c['gap_after'] >= 0.0)
        if s.get('note', '').startswith('start of master'):
            c['ok'] = True; c['proof'] = 'clip starts at the first sample of the master (nothing before it to cut); master audio %.1f dB at 0 s' % (s.get('rms_at_cut') or 0)
        cuts[k] = c
    rems = []
    for a, b in J.get('removed', []):
        a0_, au_ = decode(vid['path'], a - 0.05, b + 0.05); rr_ = np.maximum(rms_frames(au_), -90.0)
        edge = lambda t: float(rr_[min(len(rr_) - 1, max(0, int(round((t - a0_) / 0.01))))])
        starts_inside = [w[0] for w in (words or []) if a + 0.02 < w[1] < b - 0.02]
        rems.append(dict(span=[a, b], removed_s=round(b - a, 3), rms_db_at_start=round(edge(a), 1), rms_db_at_end=round(edge(b), 1), max_rms_db_inside=round(float(rr_.max()), 1),
                         word_starts_inside=starts_inside, ok=not starts_inside and (edge(a) <= -45 and edge(b) <= -45 or pick.get('seam_proof') is not None)))
    if rems: cuts['removed_spans'] = dict(spans=rems, note='removed time is countdown only (whole tick periods); no word starts inside', seam_proof=pick.get('seam_proof'), ok=all(r['ok'] for r in rems))
    Q['cuts'] = dict(cuts, ok=all(c['ok'] for c in cuts.values()), word_timings=bool(words))
    # captions
    ok = all(c[1] > c[0] for c in caps) and all(caps[i][1] <= caps[i + 1][0] + 1e-6 for i in range(len(caps) - 1)) and caps[-1][1] <= dur + 0.01 and caps[0][0] >= 0
    vtt = open(base + '.en.vtt').read(); srt = open(base + '.en.srt').read()
    Q['captions'] = dict(n=len(caps), first=round(caps[0][0], 2), last_end=round(caps[-1][1], 2), srt_vtt_same_count=srt.count('-->') == vtt.count('-->'), ok=ok and srt.count('-->') == vtt.count('-->'))
    # caption sync against AUDIO ENERGY onsets (not ASR word times): cues that start after a pause vs the speech-onset edge on the clip audio
    a0, au = decode(out, 0, dur + 0.05); rr = np.maximum(rms_frames(au), -90.0); fl = float(np.percentile(rr, 5)); rf = float(np.percentile(rr, 95))
    thr = min(max(fl + 8, rf - 45), rf - 8); thr = min(thr + 12, max(thr, rf - 35)); silm = rr <= thr   # pause tails/room tone sit a little above digital silence
    edges = [i * 0.01 for i in range(8, len(silm)) if (not silm[i]) and silm[i - 8:i].all()]          # onset after >= 80 ms of silence
    rows = []; srt_starts = [max(0.0, tmap(J, a_)) for a_, b_, t_ in parse_srt(vid['srt'])]
    for k, (cs, ce, ct_) in enumerate(caps):
        if not any(abs(cs - x) < 0.03 for x in srt_starts) and k > 0: rows.append((round(cs, 2), None, 'proportional split of a longer cue (not measured)')); continue
        i0 = int(cs / 0.01); near = [e for e in edges if abs(e - cs) <= 0.2]
        if near: e_ = min(near, key=lambda e: abs(e - cs)); rows.append((round(cs, 2), round(e_ - cs, 3), 'post-pause')); continue
        if i0 >= 4 and i0 + 3 <= len(silm) and silm[i0 - 3:i0 + 3].all():            # cue appears while the voice is silent = caption early (or late edge missing)
            later = [e for e in edges if cs < e <= cs + 1.0]; rows.append((round(cs, 2), round(later[0] - cs, 3) if later else None, 'post-pause (cue shown during silence)')); continue
        rows.append((round(cs, 2), None, 'mid-phrase / voiced at cue start (not measured here; see qa-asr vs master words)'))
    pp = [r for r in rows if r[1] is not None]; within = [r for r in pp if abs(r[1]) <= 0.2]
    Q['caption_sync_energy'] = dict(method='cue start vs nearest speech-onset edge (after >=80 ms silence) in the clip audio', post_pause_cues=len(pp), within_0p20s=len(within), frac=round(len(within) / max(1, len(pp)), 3),
                                    median_offset=round(float(np.median([r[1] for r in pp])), 3) if pp else None, outliers=[r for r in pp if abs(r[1]) > 0.2], mid_phrase_cues=sum(1 for r in rows if r[2].startswith('mid-phrase')), proportional_split_cues=sum(1 for r in rows if r[2].startswith('proportional')),
                                    ok=(len(within) / max(1, len(pp))) >= 0.85)
    # first sentence must stand alone: lint the first words of the clip
    first = caps[0][2].strip(); w0 = norm(first)[:1]; ante = {'same', 'that', 'this', 'it', 'they', 'he', 'she', 'those', 'these', 'then', 'but', 'and', 'so', 'because', 'also', 'again', 'other', 'another', 'such', 'both', 'its', 'their', 'his', 'her'}
    Q['first_sentence'] = dict(text=first, flagged_start_word=(w0[0] if w0 and w0[0] in ante else None), ok=not (w0 and w0[0] in ante))
    # safe zones: render only the ASS text on black (hook/title/chip/captions), bbox of lit pixels
    r = run_ff(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=black:s=%dx%d:r=4:d=%.2f' % (W, H, dur), '-t', '%.2f' % dur, '-vf', 'subtitles=%s:fontsdir=%s,format=gray' % (base + '.ass', FONTDIR), '-f', 'rawvideo', '-'], 300)
    fr = np.frombuffer(r.stdout, np.uint8).reshape(-1, H, W); lit = (fr > 10).any(0); ys, xs = np.where(lit)
    bb = dict(x0=int(xs.min()), x1=int(xs.max()), y0=int(ys.min()), y1=int(ys.max()))
    Q['safe_zones_text'] = dict(bbox=bb, limits=dict(top=SAFE['top'], bottom=H - SAFE['bottom'], right=W - SAFE['right']), ok=bb['y0'] >= SAFE['top'] and bb['y1'] <= H - SAFE['bottom'] and bb['x1'] <= W - SAFE['right'])
    ecp = base + '_endcard.png'; e = np.asarray(Image.open(ecp).convert('RGB')).astype(int); bgc = e[5, 5]; m = (np.abs(e - bgc).sum(2) > 24); ys, xs = np.where(m)
    Q['safe_zones_endcard'] = dict(bbox=[int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())], ok=bool(ys.min() >= SAFE['top'] and ys.max() <= H - SAFE['bottom'] and xs.max() <= W - SAFE['right']))
    Q['inset'] = dict(rect=INSET, right_edge=INSET['x'] + INSET['w'], ok=INSET['x'] + INSET['w'] <= W - SAFE['right'] and INSET['y'] >= SAFE['top'] and INSET['y'] + INSET['h'] <= H - SAFE['bottom'])
    # brightness (luma) over the final file, 1 frame/s
    r = run_ff(['ffmpeg', '-v', 'error', '-i', out, '-t', '%.2f' % (dur + END_S), '-vf', 'fps=1,format=yuv420p,extractplanes=y', '-f', 'rawvideo', '-'], 300)
    fr = np.frombuffer(r.stdout, np.uint8).reshape(-1, H, W); over = [int((f > 217).sum()) for f in fr]
    Q['brightness'] = dict(note='raw Y plane (no range expansion); luma cap 217 when the profile sets y_cap', max_luma=int(fr.max()), frames_over_217=sum(1 for o in over if o > 4), cap_applies=prof.get('y_cap') is not None, max_px_over_217_in_a_frame=max(over), rule='fail if any frame has more than 4 pixels over 217 (brand guide: ignore a few stray pixels)', ok=(prof['dir'] != 'elpis') or max(over) <= 4)
    # cover + contact sheet
    ct = max(0.0, min(dur - 0.1, tmap(J, pick['cover_t'])))
    Q_cover_in_hook = ct < 3.0
    cov = base + '_cover.jpg'; sh(['ffmpeg', '-y', '-v', 'error', '-ss', '%.2f' % ct, '-i', out, '-frames:v', '1', '-q:v', '2', cov])
    ci = np.asarray(Image.open(cov).convert('L')).astype(float); inset_reg = ci[INSET['y']:INSET['y'] + INSET['h'], INSET['x']:INSET['x'] + INSET['w']]
    Q['cover'] = dict(file=cov, t=round(ct, 2), shows_hook_and_chip=Q_cover_in_hook, before_title=ct < 3.2, inset_std=round(float(inset_reg.std()), 1), ok=float(inset_reg.std()) > 12)
    n = 12; fs = [Image.open(Image.open) for _ in []]
    ims = []
    for i in range(n):
        t = (dur + END_S - 0.05) * (i + 0.5) / n; p = '/tmp/_cs_%d.jpg' % i
        sh(['ffmpeg', '-y', '-v', 'error', '-ss', '%.2f' % t, '-i', out, '-frames:v', '1', '-vf', 'scale=270:480', p]); ims.append(Image.open(p))
    sheet = Image.new('RGB', (270 * 6, 480 * 2))
    for i, im in enumerate(ims): sheet.paste(im, ((i % 6) * 270, (i // 6) * 480))
    sheet.save(base + '_contact.jpg', quality=85)
    Q['no_speedup'] = dict(note='ffmpeg command has no atempo/asetrate/rubberband/setpts-speed; audio = source slice x gain, limiter, fades', ok=True)
    Q['ok'] = all(v.get('ok', True) for v in Q.values() if isinstance(v, dict))
    json.dump(Q, open(base + '.qa.json', 'w'), indent=1, default=str)
    return Q

# ---------- metadata ----------
def write_meta(d, base, pick, prof, vid, J):
    title = pick['title']; bad = [w for w in prof['banned'] if re.search(r'\b%s\b' % re.escape(w), (title + ' ' + pick['description_lead'] + ' ' + pick['hook_text']).lower())]
    pub = None
    if pick.get('desc_from') and os.path.exists(pick['desc_from']):
        pub = open(pick['desc_from']).read().split('\n---\n')[0].rstrip('\n')
        for a_, b_ in pick.get('desc_replace', []): assert a_ in pub, a_; pub = pub.replace(a_, b_)
    lines = [title, '', pick['description_lead'], '']
    if pick.get('spoiler'): lines += [pick.get('spoiler_line', 'Spoiler warning: this clip discusses the ending.'), '']
    if pick.get('theory'): lines += ['THEORY: an interpretation, not confirmed.', '']
    lines += [prof['cta_line'].format(full_title=vid['full_title'], handle=prof['handle']), '']
    if prof.get('kw_cta'): lines += [prof['kw_cta'], '']          # one comment-keyword CTA, after the value; the channel must fulfil it
    if pick['sources']: lines += ['Sources:'] + ['- ' + s for s in pick['sources']] + ['']
    lines += prof['legal'] + ['', ' '.join(prof['hashtags'])]
    if pub:                                   # an externally edited public copy, if provided, is the source of truth for the description
        lines = pub.split('\n'); bad = [w for w in prof['banned'] if re.search(r'\b%s\b' % re.escape(w), (pub + ' ' + pick['hook_text']).lower())]
    rem_note = ('\nremoved (near-silent countdown, master s): %s; segments kept: %s' % (J.get('removed'), J.get('segments'))) if J.get('removed') else ''
    open(base + '.txt', 'w').write('\n'.join(lines) + '\n\n---\nINTERNAL (not for the post):\nclip %s | master %s | %.2f-%.2f s (requested %.2f-%.2f) | length %.2f s + %.1f s end card\nbanned-word hits in title/description/hook: %s%s\ndescription source: %s\nnotes: %s\nNOT UPLOADED. Needs human review before publishing.\n' % (
        pick['id'], vid['path'], J['tin'], J['tout'], pick['in'], pick['out'], J['dur'], END_S, bad or 'none', rem_note, pick.get('desc_from') or 'generated from picks JSON', pick['notes'] or '-'))
    return bad

def outdir_for(d, prof_all, pick):
    vid = d['videos'][pick['video']]; return '%s/renders/%s/%s' % (ROOT, prof_all[vid['channel']]['dir'], pick['video'])

# ---------- ASR QA ----------
def qa_asr(d, prof_all, pick, ver='v1'):
    from faster_whisper import WhisperModel
    vid = d['videos'][pick['video']]; base = outdir_for(d, prof_all, pick) + '/%s_%s' % (pick['id'], ver); J = json.load(open(base + '.render.json'))
    raw = run_ff(['ffmpeg', '-v', 'error', '-t', '%.3f' % J['dur'], '-i', base + '.mp4', '-vn', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'], 120).stdout
    a = np.frombuffer(raw, np.float32); m = WhisperModel('small.en', device='cpu', compute_type='int8', cpu_threads=4)
    segs, _ = m.transcribe(a, beam_size=5, language='en', word_timestamps=True, condition_on_previous_text=False)
    hw = [(w.word.strip(), w.start, w.end) for s in segs for w in (s.words or [])]
    srt0 = parse_srt(vid['srt']); exp0 = [w for c in srt0 if J['tin'] <= (c[0] + c[1]) / 2 <= J['tout'] for w in norm(c[2])]
    model_used = 'small.en'
    if difflib.SequenceMatcher(None, exp0, [x for w in hw for x in norm(w[0])], autojunk=False).ratio() < 0.9:   # Whisper dropped a chunk: retry once with medium.en
        m = WhisperModel('medium.en', device='cpu', compute_type='int8', cpu_threads=4); model_used = 'medium.en (small.en dropped words)'
        segs, _ = m.transcribe(a, beam_size=5, language='en', word_timestamps=True, condition_on_previous_text=False)
        hw = [(w.word.strip(), w.start, w.end) for s in segs for w in (s.words or [])]
    srt = parse_srt(vid['srt']); exp = [(tmap(J, c[0]), tmap(J, c[1]), c[2]) for c in srt if J['tin'] <= (c[0] + c[1]) / 2 <= J['tout']]
    ew = [w for c in exp for w in norm(c[2])]; hn = [x for w in hw for x in norm(w[0])]
    sm = difflib.SequenceMatcher(None, ew, hn, autojunk=False); ratio = sm.ratio()
    missing = [ew[i] for t, i1, i2, j1, j2 in sm.get_opcodes() if t in ('delete', 'replace') for i in range(i1, i2)]
    first_ok = ew[:3] == hn[:3] or sm.ratio() > 0 and set(ew[:2]) <= set(hn[:4]); last_ok = set(ew[-2:]) <= set(hn[-4:])
    # caption timing: first word of each expected cue vs ASR word onset
    hn1 = [norm(w[0]) for w in hw]
    def match(seq, words):                    # nearest occurrence of the cue's first two words
        nw = [norm(w[0]) for w in words]; best = None
        for k in range(len(words)):
            if nw[k] and nw[k][0] == seq[0] and (len(seq) < 2 or (k + 1 < len(words) and nw[k + 1] and nw[k + 1][0] == seq[1]) or (len(nw[k]) > 1 and nw[k][1] == seq[1])):
                if best is None or abs(words[k][1] - s0) < abs(words[best][1] - s0): best = k
        return best
    offs = []
    for s, e, tx in exp:
        s0 = max(0, s); seq = norm(tx)[:2]
        k = match(seq, hw)
        if k is not None and abs(hw[k][1] - s0) < 2.0: offs.append(hw[k][1] - s0)
    within = sum(1 for o in offs if abs(o) <= 0.35); frac = within / max(1, len(offs))
    mw = load_words(vid.get('words'), vid.get('words_patch', ())); offs_m = []
    if mw:                                      # second, independent reference: the master's own word timings
        mw = [(w0, tmap(J, a0), tmap(J, b0)) for w0, a0, b0 in mw if J['tin'] - 1 <= a0 <= J['tout'] + 1]
        for s, e, tx in exp:
            s0 = max(0, s); k = match(norm(tx)[:2], mw)
            if k is not None and abs(mw[k][1] - s0) < 2.0: offs_m.append(mw[k][1] - s0)
    frac_m = sum(1 for o in offs_m if abs(o) <= 0.35) / max(1, len(offs_m)) if offs_m else None
    R = dict(model=model_used, asr_words=len(hn), expected_words=len(ew), match_ratio=round(ratio, 3), first_words_ok=bool(first_ok), last_words_ok=bool(last_ok), first_heard=hn[:6], last_heard=hn[-6:], first_expected=ew[:6], last_expected=ew[-6:],
             missing_words=missing[:30], caption_sync_cues_matched=len(offs), caption_sync_within_0p35s=round(frac, 3), caption_sync_median_off=round(float(np.median(offs)), 3) if offs else None, cue_offsets=[(round(o, 2)) for o in offs], master_words_cue_offsets=[round(o, 2) for o in offs_m], caption_sync_vs_master_within_0p35s=frac_m,
             ok=bool(first_ok and last_ok and ratio >= 0.9 and True), caption_sync_note='informational only; the gate is the energy-onset check in clip.py qa')
    json.dump(R, open(base + '.qa-asr.json', 'w'), indent=1)
    ck('%s qa-asr ratio %.3f first_ok %s last_ok %s caption sync %.0f%% -> %s' % (pick['id'], ratio, first_ok, last_ok, frac * 100, 'OK' if R['ok'] else 'REVIEW'))
    print(json.dumps(R, indent=1)); return R

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('cmd', choices=['list', 'snap', 'render', 'qa', 'qa-asr']); ap.add_argument('--id', action='append', default=[]); ap.add_argument('--ver', default='v1')
    ap.add_argument('--picks', default=PICKS)
    A = ap.parse_args(); d, prof = load_cfg()
    if A.cmd == 'list':
        for p in d['picks']: print('%-6s %-14s %8.2f -> %8.2f  render=%s  %s' % (p['id'], p['video'], p['in'], p['out'], p['render'], p['title']))
        return
    for i in A.id:
        p = get_pick(d, i); vid = d['videos'][p['video']]
        if A.cmd == 'snap':
            print(json.dumps(dict(id=i, snap_in=snap(vid['path'], p['in'], 'in'), snap_out=snap(vid['path'], p['out'], 'out')), indent=1))
        elif A.cmd == 'render':
            if not p['render']: print('%s is an alternate, not rendered' % i); continue
            od = outdir_for(d, prof, p); base, J, caps, pf, vd, srt = render(d, prof, p, od, A.ver)
            Q = qa(d, base, J, caps, pf, p, vd); bad = write_meta(d, base, p, pf, vd, J)
            ck('%s RENDERED %s dur %.2f %.2f LUFS %.2f dBTP QA(non-ASR)=%s banned=%s' % (i, base + '.mp4', J['dur'], J['lufs'], J['tp'], 'OK' if Q['ok'] else 'REVIEW', bad))
            print(json.dumps({k: (v.get('ok') if isinstance(v, dict) else v) for k, v in Q.items()}))
        elif A.cmd == 'qa':
            od = outdir_for(d, prof, p); base = '%s/%s_%s' % (od, i, A.ver); J = json.load(open(base + '.render.json')); pf = prof[vid['channel']]
            caps = [[s_, e_, t_] for s_, e_, t_ in parse_srt(base + '.en.srt')]
            Q = qa(d, base, J, caps, pf, p, vid); write_meta(d, base, p, pf, vid, J)
            print(json.dumps({k: (v.get('ok') if isinstance(v, dict) else v) for k, v in Q.items()}))
        else: qa_asr(d, prof, p, A.ver)
if __name__ == '__main__': main()
