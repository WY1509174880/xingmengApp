if (location.hash === '#original') {
  ;(() => {
    const $ = (s) => document.querySelector(s),
      app = $('#app'),
      dlg = $('#popup')
    const paths = {
      back: 'M19 12H5m7-7-7 7 7 7',
      next: 'M5 12h15m-6-6 6 6-6 6',
      chev: 'm9 5 7 7-7 7',
      x: 'M6 6l12 12M6 18 18 6',
      play: 'M6 4v16l14-8Z',
      pause: 'M8 5v14M16 5v14',
      full: 'M3 9V3H9M15 3H21V9M21 15V21H15M9 21H3V15',
      pin: 'M19 10c0 5-7 12-7 12S5 15 5 10a7 7 0 1 1 14 0ZM15 10a3 3 0 1 1-6 0a3 3 0 1 1 6 0',
      clock: 'M22 12a10 10 0 1 1-20 0a10 10 0 1 1 20 0M12 6v6l4 2',
      history: 'M3 11a9 9 0 1 1 1 7M2 5v6h6M12 7v6l4 2',
      bag: 'M4 8H20L21 21H3ZM8 10V6a4 4 0 0 1 8 0v4',
      settings:
        'M3 6h4m4 0h10M3 18h10m4 0h4M9 8a2 2 0 1 1 0-4a2 2 0 1 1 0 4M15 20a2 2 0 1 1 0-4a2 2 0 1 1 0 4M3 12h11m4 0h3M16 14a2 2 0 1 1 0-4a2 2 0 1 1 0 4',
      eye: 'M1 12Q12 -3 23 12Q12 27 1 12M15 12a3 3 0 1 1-6 0a3 3 0 1 1 6 0',
      explore: 'M22 12a10 10 0 1 1-20 0a10 10 0 1 1 20 0M16 8l-2.4 5.6L8 16l2.4-5.6Z',
      branch:
        'M6 17V7m0 8c0-5 12-2 12-8M6 7a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5M18 7a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5M6 22a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5',
      star: 'M12 1Q13 11 23 12Q13 13 12 23Q11 13 1 12Q11 11 12 1Z',
      quill: 'M3 21 12 12M6 18C4 8 13 2 22 2c0 4-2 8-4 10l-5 1 2 2q-3 3-9 3Z',
      magic:
        'm14 3 1.7 5.3L21 10l-5.3 1.7L14 17l-1.7-5.3L7 10l5.3-1.7ZM5 14l1 3 3 1-3 1-1 3-1-3-3-1 3-1ZM5 2v4M3 4h4',
      heart: 'M20 5c-3-3-7-1-8 1-1-2-5-4-8-1-6 6 4 13 8 16 4-3 14-10 8-16Z',
      photo: 'M3 3H21V21H3ZM3 17l6-6 5 5 3-3 4 4M16 8a1 1 0 1 1-2 0a1 1 0 1 1 2 0',
      ticket: 'M2 5H22V10Q17 12 22 14V19H2V14Q7 12 2 10ZM15 5v3m0 3v2m0 3v3',
      wind: 'M2 8h11a3 3 0 1 0-3-3M2 12h17a2 2 0 1 0-2-2M2 16h10a3 3 0 1 1-3 3',
      wave: 'M2 8q3-4 6 0t6 0t8 0M2 14q3-4 6 0t6 0t8 0M2 20q3-4 6 0t6 0t8 0',
      camera: 'M2 7h5l2-3h6l2 3h5v13H2ZM16 13a4 4 0 1 1-8 0a4 4 0 1 1 8 0',
      lock: 'M5 10h14v11H5ZM8 10V7a4 4 0 1 1 8 0v3M12 15v2',
      check: 'm4 12 5 5 11-11',
      book: 'M12 6Q7 3 2 5V20Q7 18 12 21Q17 18 22 20V5Q17 3 12 6V21',
      list: 'M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1',
      send: 'M2 11L22 2L14 22L11 13ZM11 13L22 2',
    }
    function ic(k) {
      return !k
        ? ''
        : '<svg class="ic ' +
            k +
            '" viewBox="0 0 24 24" aria-hidden="true"><path d="' +
            paths[k] +
            '"/></svg>'
    }
    function B(a, l, k = '', c = '', title = '') {
      return (
        '<button data-a="' +
        a +
        '" class="' +
        c +
        '" ' +
        (title ? 'title="' + title + '" aria-label="' + title + '"' : '') +
        '>' +
        ic(k) +
        l +
        '</button>'
      )
    }
    function esc(t) {
      return String(t)
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
    }
    const logo =
      '<span class="logo"><svg viewBox="-3 -3 46 46"><path fill="#8beaff" d="M20 1L24 14L38 18L24 23L20 37L15 23L2 18L15 14Z"/><ellipse cx="20" cy="20" rx="21" ry="6" transform="rotate(-34 20 20)" stroke="white" fill="none" stroke-width="2"/></svg>星梦</span>'
    const XM = window.XM
    let prefs = { speed: 1, follow: false, big: false, fade: true }
    let s = null,
      session = null,
      ep = 1,
      auto = false,
      timer,
      notice,
      hidden = false,
      activeBg = '',
      activeFace = '',
      busy = false
    const storage = 'xm.theater.summer.display.v1'
    try {
      const local = JSON.parse(localStorage.getItem(storage) || '{}')
      for (const k of ['follow', 'big', 'fade']) prefs[k] = local[k] === true
      prefs.fade = local.fade !== false
      if ([0.75, 1, 1.5, 2].includes(local.speed)) prefs.speed = local.speed
    } catch {}
    function save() {
      try {
        localStorage.setItem(storage, JSON.stringify(prefs))
      } catch {}
    }
    function tip(t) {
      let box = $('#notice')
      box.textContent = t
      clearTimeout(notice)
      box.classList.add('on')
      notice = setTimeout(() => box.classList.remove('on'), 3400)
    }
    function indexOfEpisode(e) {
      return path()
        .reverse()
        .find((n) => n.frame.original?.ep === e)
    }
    function complete(e) {
      return session?.nodes.some((n) => n.frame.original?.ep === e && n.frame.ending)
    }
    function path() {
      const nodes = session?.nodes || [],
        index = new Map(nodes.map((n) => [n.id, n]))
      let list = [],
        p = index.get(session?.head)
      while (p && list.length < nodes.length) {
        list.push(p)
        p = index.get(p.parent)
      }
      return list.reverse()
    }
    function setFrame() {
      const { original, ending } = session.frame
      ep = original.ep
      s = { ...original, ending, mode: 'o' }
    }
    function current() {
      const { scene: c, actions } = session.frame
      const face = /^(alt|looks|cast)\d$/.test(c.visual) ? c.visual : ''
      // Older originals stored a truncated actions array and a separate local exploration hint.
      const legacy = !('next_label' in s)
      const options = s.next ? [] : legacy ? s.options.filter(([id]) => id !== 'find') : actions
      const advanceLabel = s.next_label || '继续'
      return { ...c, bg: face ? 'station' : c.visual, face, next: s.next, options, advanceLabel }
    }
    async function performRequest(request, effect) {
      if (busy) return
      busy = true
      clearTimeout(timer)
      const pending = setTimeout(() => tip('正在同步剧场进度…'), 550)
      try {
        const result = await request()
        if (result?.frame) {
          session = result
          setFrame()
        }
        close(false)
        effect?.(result)
      } catch (err) {
        auto = false
        if (err?.code === 'STALE_HEAD') {
          const latest = await XM.open('original', {}).catch(() => null)
          if (latest?.frame) {
            session = latest
            setFrame()
            roam = false
            hidden = false
            render()
          }
        } else if (!session?.frame) home(1)
        else if (s && !roam && !dlg.open) render()
        if (dlg.open) close(false)
        tip(
          err?.code === 'STALE_HEAD'
            ? '其他窗口已更新进度，请核对当前画面后再继续。'
            : err?.message || '进度同步失败，请重试',
        )
      } finally {
        clearTimeout(pending)
        busy = false
        if (!roam && !dlg.open) schedule()
      }
    }
    function init() {
      return performRequest(
        () => XM.open('original', {}),
        () => home(ep),
      )
    }
    function start(e, m) {
      if (!episodes[e] || (e === 2 && !complete(1))) return
      if (m === 'f') return XM.navigate('free')
      auto = false
      if (e === 2 && session?.frame.ending && session.frame.original.ep === 1) return go('port')
      const existing = indexOfEpisode(e)
      if (existing && existing.id !== session.head) return restore(existing.id)
      if (existing) {
        setFrame()
        render()
        return
      }
      return performRequest(
        () => XM.open('original', {}),
        () => render(),
      )
    }
    function go(id) {
      if (!id) return
      return performRequest(
        () => XM.turn({ kind: 'original', id }),
        () => {
          if (s.ending) auto = false
          render()
        },
      )
    }
    function restore(id) {
      auto = false
      return performRequest(
        () => XM.restore(id),
        () => {
          roam = false
          hidden = false
          render()
          tip('已恢复这一幕，其他路线仍留在星轨里')
        },
      )
    }
    function restart() {
      const startId = ep === 2 ? 'port' : 'start'
      const origin = path().find((n) => n.frame.original?.id === startId)
      if (origin) return restore(origin.id)
      return performRequest(
        () => XM.open('original', { episode: 1, restart: true }),
        () => render(),
      )
    }
    function home(e = ep) {
      if (!episodes[e]) return
      close(false)
      s = null
      hidden = false
      ep = e
      auto = false
      roam = false
      render()
    }
    function paint(bg, face = '') {
      if (activeBg !== bg) {
        activeBg = bg
        $('#art').innerHTML = '<div id="scene" class="bg ' + bg + '"></div><div id="face"></div>'
        activeFace = ''
      }
      if (activeFace !== face) {
        activeFace = face
        $('#face').innerHTML = face
          ? '<div class="sprite ' + face.slice(0, -1) + ' pos' + face.slice(-1) + '"></div>'
          : ''
      }
    }
    const eps = (i) => 'EP. 0' + i
    const titleArt =
      '<div class="lettering"><div>末<span>班</span>车<span>前</span></div><svg viewBox="0 0 480 68"><path d="M6 49Q114 14 324 16T467 2Q455 22 308 19T6 49" fill="currentColor"/><path d="M43 56Q104 24 374 12M248 23Q364 33 442 15" fill="none" stroke="currentColor" stroke-width=".9"/><path d="M403 0Q404 18 425 19Q405 19 403 39Q401 20 381 19Q401 18 403 0M428 25l2 5 6 2-6 1-2 6-1-6-6-1 6-2z" fill="currentColor"/></svg></div>'
    function cover() {
      paint(epCover[ep])
      const secondLocked = !complete(1)
      const locked = ep === 2 && secondLocked
      let playButton = (m) => {
        const old = m === 'o' && indexOfEpisode(ep),
          prompt =
            m === 'f'
              ? '继续自由路线'
              : old?.frame.ending
                ? '查看结局'
                : old?.parent
                  ? '继续上次'
                  : '观看与选择'
        return B(
          'play-' + m,
          '<span>' + modeName[m] + '<small>' + prompt + '</small></span>' + ic('chev'),
          m === 'o' ? 'play' : 'magic',
          'mode ' + m,
        )
      }
      return (
        '<header><div class="brand">' +
        B('exit', '', 'back', 'icon round', '返回剧场') +
        logo +
        '<i></i>剧场</div><div class="tools">' +
        B('follow', prefs.follow ? '已追更' : '追更', 'heart', 'follow ' + (prefs.follow ? 'liked' : '')) +
        B('trail', '星轨', 'branch', 'wideBtn') +
        B('settings', '', 'settings', 'icon', '播放设置') +
        B('full', '', 'full', 'icon', '全屏 F') +
        '</div></header>' +
        '<section id="cover"><div class="label"><span></span>BEFORE THE LAST TRAIN</div>' +
        titleArt +
        '<h2><b>' +
        eps(ep) +
        '</b>' +
        episodes[ep] +
        '</h2><p>' +
        epIntro[ep] +
        '</p><div class="actions">' +
        (locked
          ? B('ep-1', '先完成第一话', 'lock', 'primary')
          : playButton('o') + playButton('f')) +
        '</div></section>' +
        '<footer><div class="episodes"><div class="stripTitle"><strong>剧集</strong><small>第一季</small></div>' +
        episodes.slice(1)
          .map((_, index) => index + 1)
          .map((i) =>
            B(
              'ep-' + i,
              '<span class="thumb ' +
                epCover[i] +
                '">' +
                (complete(i) ? ic('check') : '') +
                '</span><span><small>' +
                eps(i) +
                (i === 2 && secondLocked ? ' · 待解锁' : '') +
                '</small><b>' +
                episodes[i] +
                '</b></span>',
              '',
              'ep ' + (ep === i ? 'selected' : '') + (i === 2 && secondLocked ? ' locked' : ''),
            ),
          )
          .join('') +
        '</div>' +
        B('about', '作品档案', 'book', 'about') +
        '</footer>'
      )
    }
    function top(c) {
      return (
        '<header><div class="brand">' +
        B('home', '', 'back', 'icon round', '返回剧集') +
        '<div class="chapter"><b>末班车前</b><small>' +
        eps(ep) +
        '　' +
        episodes[ep] +
        '</small></div></div><div class="tools">' +
        B('mode', modeName.o, 'book', 'tag') +
        B('trail', '', 'branch', 'icon', '星轨与读档') +
        B('settings', '', 'settings', 'icon', '播放设置') +
        B('hide', '', 'eye', 'icon', '隐藏界面 H') +
        B('full', '', 'full', 'icon', '全屏 F') +
        '</div></header>' +
        '<div class="where">' +
        ic('pin') +
        esc(c.place.split(' · ')[0]) +
        '<i></i>' +
        esc(c.time) +
        '</div>'
      )
    }
    function dock(c, wait) {
      return (
        '<div class="dock"><div class="controls">' +
        B(
          'auto',
          auto ? (wait ? '自动 · 等待' : '暂停') : '自动',
          auto ? 'pause' : 'play',
          auto ? 'active' : '',
          '自动播放或暂停 A',
        ) +
        B('speed', prefs.speed + '×', '', 'spd', '播放速度') +
        '<i></i>' +
        B('history', '回看', 'history') +
        (session.frame.canExplore ? B('explore', '探索', 'explore') : '') +
        B('bag', '物品', 'bag') +
        '</div><div class="right">' +
        B('talk', '介入剧情', 'quill', 'intervene') +
        (!wait
          ? B('advance', esc(c.advanceLabel) + ic('chev'), '', 'continue', esc(c.advanceLabel) + ' · 空格')
          : '') +
        '</div></div>'
      )
    }
    function render() {
      clearTimeout(timer)
      clearTimeout(notice)
      $('#notice').classList.remove('on')
      save()
      document.body.className =
        (s ? 'stage' : 'cover') +
        (prefs.big ? ' large' : '') +
        (!prefs.fade ? ' still' : '') +
        (hidden ? ' hidden' : '')
      if (!s) {
        app.innerHTML = cover()
        return
      }
      if (s.ending) {
        app.innerHTML = ending()
        return
      }
      let c = current(),
        search = ['search', 'harbor'].includes(s.id),
        wait = search || c.options.length
      document.body.classList.toggle('nightScene', ep === 2)
      paint(c.bg, c.face)
      let choices = c.options
        .map(([id, t], i) =>
          B(
            'choose-' + id,
            '<b>0' +
              (i + 1) +
              '</b><span>' +
              esc(t) +
              '</span>' +
              ic(i === 2 ? 'star' : 'chev'),
            '',
            'option',
          ),
        )
        .join('')
      if (search) {
        document.body.classList.add('searching')
        app.innerHTML = exploring(false)
        locate()
        return
      }
      app.innerHTML =
        top(c) +
        (choices ? '<div class="choices">' + choices + '</div>' : '') +
        '<section class="caption"><div class="reading ' +
        (choices ? 'fixed' : '') +
        '"><div class="speaker">' +
        ic('star') +
        esc(c.who) +
        '<span></span></div><div class="words">' +
        esc(c.words) +
        (!wait ? '<i class="blink"></i>' : '') +
        '</div></div>' +
        dock(c, wait) +
        '</section>'

      schedule()
    }
    function schedule() {
      clearTimeout(timer)
      if (
        busy ||
        roam ||
        !s ||
        !auto ||
        dlg.open ||
        s.ending ||
        hidden ||
        document.hidden ||
        ['search', 'harbor'].includes(s.id)
      )
        return
      let c = current()
      if (!c.next) return
      timer = setTimeout(advance, Math.max(3200, 1800 + c.words.length * 94) / prefs.speed)
    }
    function advance() {
      if (busy || roam || !s || s.ending || dlg.open || hidden || ['search', 'harbor'].includes(s.id)) return
      let c = current()
      if (c.next) go(c.next)
    }
    function ending() {
      paint(session.frame.scene.visual)
      return (
        '<header>' +
        B('home', '剧集', 'back') +
        B('trail', '星轨', 'branch') +
        '</header><section class="end"><div class="label">' +
        eps(ep) +
        '　 /　 ' +
        '原作结局' +
        '</div><h1>' +
        esc(session.frame.scene.title) +
        '</h1><p>' +
        (ep === 1 ? '这一晚的选择，会留在下一话里。' : '第一季 · 未完待续') +
        '</p><div class="row">' +
        (s.next && episodes[ep + 1]
          ? B('nextEp', esc(s.next_label || '下一话 · ' + episodes[ep + 1]), 'play', 'primary')
          : '') +
        B('again', '从头游玩', 'history', 'soft') +
        B('trail', '回到选择点', 'branch', 'soft') +
        '</div></section>'
      )
    }
    let roam = false
    function exploring(manual) {
      const pts = session.frame.spots,
        count = pts.filter((spot) => spot.found).length
      return (
        '<div class="finder"><header>' +
        B('leave', manual ? '返回剧情' : '回到剧情', 'back', 'soft') +
        '<div class="tools">' +
        B('bag', '随身物品', 'bag', 'soft') +
        B('talk', '介入剧情', 'quill', 'intervene') +
        '</div></header><div id="points">' +
        pts
          .map(({ id, x, name, found }) =>
            B(
              'item-' + id,
              '<span>' + ic(found ? 'check' : 'star') + '</span><b>' + esc(name) + '</b>',
              '',
              'hot ' + (found ? 'found' : '') + ' ' + (x > 0.7 ? 'west' : ''),
            ),
          )
          .join('') +
        '</div><div class="seek"><div><small>' +
        ic('explore') +
        ' 场景探索　' +
        count +
        ' / ' +
        pts.length +
        '</small><b>' +
        epPlace[ep] +
        ' · ' +
        (count === pts.length ? '已找到全部线索' : '点击光点查看线索') +
        '</b></div>' +
        B('leave', (manual ? '返回剧情' : esc(s.next_label || '继续')) + ic('next'), '', 'primary') +
        '</div></div>'
      )
    }
    function locate() {
      const el = $('#points')
      if (!el) return
      let w = innerWidth,
        h = innerHeight,
        r = ep === 1 ? 1586 / 992 : 1672 / 941,
        aw = Math.max(w, h * r),
        ah = aw / r
      for (let [j, { x, y }] of session.frame.spots.entries()) {
        let e = el.children[j],
          xx = w / 2 + (x - 0.5) * aw,
          yy = h / 2 + (y - 0.5) * ah
        // Show the whole panorama on a narrow screen so each target stays on the object.
        if (w / h < 1.13) {
          xx = w * x
          yy = h * 0.46 + ((y - 0.5) * w) / r
        }
        e.style.left = Math.max(22, Math.min(w - 22, xx)) + 'px'
        e.style.top = Math.max(100, Math.min(h - 128, yy)) + 'px'
      }
    }
    function openExplore() {
      if (!session.frame.canExplore) return
      clearTimeout(timer)
      roam = true
      document.body.classList.add('searching')
      paint(ep === 1 ? 'station' : 'night')
      app.innerHTML = exploring(true)
      locate()
    }
    function leave() {
      let manual = roam
      roam = false
      if (manual) return render()
      go(current().next)
    }
    function panelOpen(id, title, body, kind = '') {
      clearTimeout(timer)
      dlg.dataset.panel = id
      dlg.className = kind
      dlg.innerHTML =
        '<div class="panelTop"><h2 id="paneltitle">' +
        title +
        '</h2>' +
        B('close', '', 'x', 'icon', '关闭') +
        '</div><div class="panelBody">' +
        body +
        '</div>'
      if (!dlg.open) dlg.showModal()
      dlg.scrollTop = 0
    }
    function close(resumePlay = true) {
      if (dlg.open) dlg.close()
      dlg.replaceChildren()
      if (resumePlay && !roam) schedule()
    }
    function inspect(k, bag = false) {
      const found = session.frame.bag.find((item) => item.id === k)
      if (!found) {
        if (bag || !session.frame.spots.some((spot) => spot.id === k && !spot.found)) return
        return performRequest(
          () => XM.turn({ kind: 'original', id: 'inspect', item_id: k }),
          () => {
            if (roam) openExplore()
            else render()
            inspect(k)
          },
        )
      }
      const [name, icon, desc] = [esc(found.name), found.icon, esc(found.desc)]
      const read = s.read_actions?.[k]
      const art = icon === 'photo' ? 'station' : icon === 'camera' ? 'night' : null
      const view =
        icon === 'ticket'
          ? '<div class="paper"><small>' +
            name +
            '</small><b>' +
            desc.split('\n')[0] +
            '</b><strong>' +
            esc(found.status) +
            '</strong></div>'
          : art
            ? '<div class="snap"><div class="bg ' + art + '"></div><span>' + name + '</span></div>'
            : '<div class="object">' + ic(icon) + '</div>'
      panelOpen(
        'object',
        bag ? '随身物品' : '场景发现',
        view +
          '<h3>' +
          name +
          '</h3><p>' +
          desc +
          '</p>' +
          (read ? B((bag ? 'flipbag-' : 'flip-') + k, esc(read[1]), 'photo', 'soft') : '') +
          B(bag ? 'bag' : 'close', bag ? '返回物品' : '收好，继续探索', 'check', 'primary'),
        'objectPanel',
      )
    }
    function flip(k, bag) {
      const read = s.read_actions?.[k]
      if (!read) return
      return performRequest(
        () => XM.turn({ kind: 'original', id: read[0], item_id: k }),
        () => {
          if (roam) openExplore()
          else render()
          inspect(k, bag)
        },
      )
    }
    function inventory() {
      panelOpen(
        'bag',
        '随身物品',
        '<div class="inventory">' +
          session.frame.bag
            .map((b) => B('see-' + b.id, '<span>' + esc(b.name) + '</span>', b.icon))
            .join('') +
          '</div><p>从场景里带走的物品，会陪你进入下一话。</p>',
        'side',
      )
    }
    function intervene() {
      if (!s || s.ending) return
      auto = false
      panelOpen(
        'talk',
        '从这一刻开始演绎',
        '<p>保留当前原作进度，带着此刻的人物关系、物品和探索发现，另开一条自由路线。</p>' +
          '<div class="row">' +
          B('close', '留在原作', 'book', 'soft') +
          B('send', '开始演绎', 'quill', 'primary') +
          '</div>',
      )
    }
    function speak() {
      if (s && !s.ending) return performRequest(() => XM.intervene())
    }
    function mode() {
      panelOpen(
        'mode',
        '演出模式',
        '<div class="list">' +
          B('original', '<span><b>原作模式</b><small>正在观看</small></span>' + ic('check'), 'book') +
          B(
            'free',
            '<span><b>自由演绎</b><small>保留当前进度，从此刻另开一条路线</small></span>' + ic('chev'),
            'magic',
          ) +
          '</div><p>回到原作时，仍从介入前的位置继续。</p>',
      )
    }
    function entry(n, history, other = false) {
      const c = n.frame.scene,
        active = n.id === session.head,
        idx = session.nodes.indexOf(n)
      let title = history ? c.words : c.title
      if (other) title = '其他路线 · 第 ' + n.frame.turn + ' 幕'
      else if (n.action?.id === 'inspect') {
        const item = n.frame.bag.find((b) => b.id === n.action.item_id)
        title = '发现 · ' + (item?.name || '物品')
      } else if (n.action?.item_id && n.action.text) title = n.action.text
      return B(
        active ? 'close' : 'rewind-' + idx,
        '<span><small>' +
          eps(c.episode) +
          ' · ' +
          esc(c.time) +
          (history ? ' · ' + esc(c.who) : '') +
          '</small>' +
          esc(title) +
          '</span>' +
          (active ? '<small>当前</small>' : ic('chev')),
        '',
        active ? 'current' : '',
      )
    }
    function trail() {
      const line = path(),
        ids = new Set(line.map((n) => n.id))
      const rest = session?.nodes.filter((n) => !ids.has(n.id)) || []
      const show = (ns, other = false) =>
        '<div class="path">' + ns.map((n) => entry(n, false, other)).join('') + '</div>'
      panelOpen(
        'trail',
        '我的星轨',
        line.length
          ? '<h3>当前原作路线</h3>' +
              show(line) +
              (rest.length ? '<h3>其他路线</h3>' + show(rest, true) : '') +
              (s ? B('again', '重新开始本话', 'history', 'soft') : '') +
              '<p>回到曾经的一幕再做选择，会保留原路线和当时的物品。</p>'
          : '<p>开始观看后，你的选择会留在这里。</p>',
        'side',
      )
    }
    function historyPanel() {
      panelOpen(
        'history',
        '对白回看',
        '<div class="log">' +
          path()
            .map((n) => entry(n, true))
            .join('') +
          '</div><p>点击任意一段，可以回到那一刻。</p>',
        'side',
      )
      let area = $('.panelBody')
      area.scrollTop = area.scrollHeight
    }
    function settings() {
      panelOpen(
        'settings',
        '播放设置',
        '<h3>自动播放速度</h3><div class="row">' +
          [0.75, 1, 1.5, 2]
            .map((v) => B('set-' + v, v + '×', '', v === prefs.speed ? 'primary' : 'soft'))
            .join('') +
          '</div><h3>对白字号</h3><div class="row">' +
          B('size-0', '标准', '', prefs.big ? 'soft' : 'primary') +
          B('size-1', '大字', '', prefs.big ? 'primary' : 'soft') +
          '</div><h3>转场与微光</h3><div class="row">' +
          B('motion-1', '开启', '', prefs.fade ? 'primary' : 'soft') +
          B('motion-0', '关闭', '', prefs.fade ? 'soft' : 'primary') +
          '</div><p>空格　推进　 /　 A　自动播放<br>H　隐藏界面　 /　 F　全屏　 /　 I　介入</p>',
      )
    }
    function about() {
      panelOpen(
        'about',
        '作品档案',
        '<div class="aboutArt summer"></div><h3>末班车前 · 第一季</h3><p>海岬线的最后一个夏天。你是即将离开小镇的毕业生，夏澄是从小和你抢靠窗位置的那个人。</p><h3>原作模式</h3><p>按作者剧本观看。在探索和选择处停下，随时可以另开一条自由路线。</p><h3>自由演绎</h3><p>在任意对白处介入，留下新的约定。再选择接回原作，或陪她错过这趟车。</p><small>星梦剧场 · 原作模式按作者剧本播放。自由演绎由 AI 续写，追更仅在本机保存。</small>',
      )
    }
    async function full() {
      try {
        if (document.fullscreenElement) await document.exitFullscreen()
        else await document.documentElement.requestFullscreen()
      } catch {
        tip('当前浏览器不支持全屏，可使用 F11')
      }
    }
    function perform(a, b) {
      if (busy || !a) return
      let [cmd, arg] = a.split('-')
      switch (cmd) {
        case 'exit':
          return XM.exit()
        case 'follow':
          prefs.follow = !prefs.follow
          render()
          return tip(prefs.follow ? '已加入本地追更' : '已取消追更')
        case 'settings':
          return settings()
        case 'size':
        case 'motion':
        case 'set':
          if (cmd === 'size') prefs.big = !!+arg
          else if (cmd === 'motion') prefs.fade = !!+arg
          else prefs.speed = +arg
          render()
          return settings()
        case 'about':
          return about()
        case 'full':
          return full()
        case 'play':
          return start(ep, arg)

        case 'ep':
          return home(+arg)
        case 'home':
          return home()
        case 'again':
          return restart()
        case 'nextEp':
          return go(s.next)
        case 'advance':
          return advance()
        case 'auto':
          auto = !auto
          render()
          return
        case 'speed':
          prefs.speed = { 1: 1.5, 1.5: 2, 2: 0.75, 0.75: 1 }[prefs.speed]
          render()
          return
        case 'trail':
          return trail()
        case 'rewind':
          return restore(session.nodes[+arg].id)
        case 'choose':
          return go(arg)
        case 'close':
          return close()
        case 'talk':
          return intervene()
        case 'mode':
          return mode()
        case 'original':
          return close()
        case 'free':
          return intervene()
        case 'send':
          return speak()

        case 'history':
          return historyPanel()
        case 'bag':
          return inventory()
        case 'explore':
          return openExplore()
        case 'leave':
          return leave()
        case 'item':
          return inspect(arg)
        case 'flip':
        case 'flipbag':
          return flip(arg, cmd === 'flipbag')
        case 'see':
          return inspect(arg, true)
        case 'hide':
          hidden = !hidden
          document.body.classList.toggle('hidden', hidden)
          return schedule()
      }
    }
    document.addEventListener('click', (e) => {
      if (hidden) return perform('hide')
      let b = e.target.closest('button')
      if (b) {
        perform(b.dataset.a, b)
        return
      }
      if (e.target === dlg) {
        let r = dlg.getBoundingClientRect()
        if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) close()
        return
      }
      if (!dlg.open && !roam && s && !s.ending && !e.target.closest('header,.dock,.choices,.finder'))
        advance()
    })
    dlg.addEventListener('cancel', (e) => {
      e.preventDefault()
      close()
    })
    document.addEventListener('keydown', (e) => {
      if (busy || e.isComposing || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return
      if (dlg.open) return
      if (e.key.toLowerCase() === 'f') return full()
      if (!s || s.ending) return
      if (e.key === 'Escape') {
        if (hidden) return perform('hide')
        if (roam) return leave()
        if (auto) {
          auto = false
          render()
        }
        return
      }
      if (roam || ['search', 'harbor'].includes(s.id)) {
        if (e.key.toLowerCase() === 'i') intervene()
        return
      }
      if (e.key === ' ' && e.target.tagName !== 'BUTTON') {
        e.preventDefault()
        advance()
      }
      if (e.key === 'ArrowRight') advance()
      if (e.key.toLowerCase() === 'h') perform('hide')
      if (!hidden && e.key.toLowerCase() === 'a') perform('auto')
      if (!hidden && e.key.toLowerCase() === 'i') intervene()
    })
    window.addEventListener('resize', locate)
    document.addEventListener('visibilitychange', schedule)
    $('#dust').innerHTML = Array.from(
      { length: 26 },
      (_, i) =>
        '<i style="left:' +
        ((i * 71) % 99) +
        '%;top:' +
        ((i * 37) % 95) +
        '%;animation-delay:-' +
        i * 0.87 +
        's"></i>',
    ).join('')
    render()
    init()
  })()
}
