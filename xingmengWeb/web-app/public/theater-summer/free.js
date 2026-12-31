// Server-backed free performance for 《末班车前》. The original player owns the cover.
;(() => {
  if (location.hash === '#original') return
  const $ = (s) => document.querySelector(s)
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
    return !Object.hasOwn(paths, k)
      ? ''
      : '<svg class="ic ' +
          k +
          '" viewBox="0 0 24 24" aria-hidden="true"><path d="' +
          paths[k] +
          '"/></svg>'
  }

  paths.people = 'M17 8a5 5 0 1 1-10 0a5 5 0 0 1 10 0M3 21a9 7 0 0 1 18 0'
  paths.link = 'M12 2l3 3-3 3-3-3ZM4 14l3 3-3 3-3-3Zm16 0 3 3-3 3-3-3ZM5 13l4-6m6 0 4 6M8 17h8'
  paths.orbit = 'M12 3q1 7 8 9-7 1-8 9-1-8-8-9 7-2 8-9ZM8 10C-4 18 1 23 14 15S24 1 16 6'
  paths.pack = 'M5 9a7 7 0 0 1 14 0v11a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1ZM9 21v-7h6v7M10 8h4M2 13v5m20-5v5'
  const esc = (s) =>
    String(s ?? '')
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;')

  const btn = (cmd, label = '', icon = '', cls = '', title = '') =>
    `<button type="button" data-c="${esc(cmd)}" class="${cls}" ${title ? `title="${esc(title)}" aria-label="${esc(title)}"` : ''}>${ic(icon)}${label}</button>`
  const mini = (cmd, k, title) => btn(cmd, '', k, 'vmini', title)
  const cta = (cmd, label, icon = 'next') => btn(cmd, esc(label) + ic(icon), '', 'glow')
  const alt = (cmd, label, icon = '') => btn(cmd, esc(label), icon, 'pale')
  const nav = [
    ['people', '人物', '人物档案', 'CHARACTERS'],
    ['pack', '物品', '随身物品', 'BELONGINGS'],
    ['link', '关系', '关系图谱', 'CONNECTIONS'],
    ['explore', '探索', '场景探索', 'EXPLORE'],
    ['orbit', '星轨', '我的星轨', 'STAR TRAIL'],
  ]
  const app = $('#app')
  const api = window.XM
  const isSprite = (k) => /^(cast|alt|looks)[012]$/.test(k)
  const imageClass = (k) =>
    ['night', 'go', 'surprise', 'summer', 'station', 'linzhi', 'luyu'].includes(k) || isSprite(k)
      ? k
      : 'station'
  const portrait = (key, cls = '') => {
    const k = imageClass(key)
    return `<div class="portrait ${cls} ${isSprite(k) ? k.slice(0, -1) + ' pos' + k.at(-1) : k + ' single'}"></div>`
  }
  const person = (id) => frame.people.find((p) => p.id === id)
  const hasExplore = () => frame.canExplore && frame.spots.length > 0 && !frame.ending
  const beatsOf = (f) => (f.beats?.length ? f.beats : [f.scene])
  let session,
    byId,
    frame,
    beats = [],
    beatIndex = 0
  let pane = '',
    sel = '',
    draft = '',
    draftAction,
    editDraft,
    failed,
    pending = '',
    tipTimer,
    big = false,
    hidden = false,
    unread = []
  let auto = false,
    timer,
    afterBeats = '',
    cancelled = false
  const moreBeats = () => beatIndex < beats.length - 1
  const shot = () => beats[beatIndex]
  function lastAction() {
    const node = byId.get(session.head)
    if (!node.parent || !node.action?.text || moreBeats()) return
    // Never echo saved metadata or the generated scene into the player's next action.
    const { kind, id, item_id, text } = node.action
    if (['input', 'action', 'spot', 'item'].includes(kind)) return { kind, id, item_id, text }
  }
  function actionText(action) {
    if (action.text) return action.text
    if (action.kind === 'spot') return '探索' + frame.spots.find((s) => s.id === action.id)?.name
    const choices = action.kind === 'item'
      ? frame.bag.find((b) => b.id === action.item_id)?.actions
      : frame.actions
    return choices?.find(([id]) => id === action.id)?.[1] || '上次行动'
  }
  function sameCursor(result) {
    return result.id === session.id && result.head === session.head && result.generation === session.generation
  }
  const path = (id) => {
    const backwards = []
    for (let n = byId.get(id); n; n = byId.get(n.parent)) backwards.push(n)
    return backwards.reverse()
  }
  function note(message) {
    clearTimeout(tipTimer)
    const box = $('#notice')
    box.textContent = message
    box.classList.add('on')
    tipTimer = setTimeout(() => box.classList.remove('on'), 3600)
  }
  // Presentation defaults never become dialogue, memory, or a replacement save.
  const list = value => Array.isArray(value) ? value : []
  const records = value => list(value).filter(v => v && typeof v === 'object' && !Array.isArray(v))
  const text = value => typeof value === 'string' ? value : ''
  const choices = value => list(value).filter(row =>
    Array.isArray(row) && text(row[0]) && text(row[1]).trim())
  const position = n => Number.isFinite(n) ? Math.max(0, Math.min(n, 1)) : 0.5

  function displayFrame(raw) {
    const scene = raw.scene || {}
    const shots = records(raw.beats).filter(b => text(b.words).trim())
    const last = shots.at(-1)
    return {
      ...raw,
      scene: {
        ...scene, episode: Number.isSafeInteger(scene.episode) ? scene.episode : 1,
        title: text(scene.title) || '自由演绎', words: text(scene.words) || last?.words || '',
        who: text(scene.who) || last?.who || '', visual: text(scene.visual) || last?.visual || '',
      },
      beats: shots,
      people: records(raw.people).map(p => ({...p, notes: list(p.notes).filter(text)})),
      bag: records(raw.bag).map(item => ({...item, actions: choices(item.actions)})),
      edges: records(raw.edges),
      spots: records(raw.spots).filter(p => text(p.id)).map(p => ({...p, x:position(p.x), y:position(p.y)})),
      actions: choices(raw.actions),
      canExplore: raw.canExplore === true,
      ending: raw.ending === true,
    }
  }

  function mount(result, mode, redoTurn) {
    const index = new Map(result.nodes.map(n => [n.id, n]))
    const head = index.get(result.head)
    if (!head?.frame) throw Error('未找到当前幕，请重新同步进度。')
    // Only normalize this route. Do not materialize the stubs of other branches.
    for (let n = head; n; n = index.get(n.parent)) {
      index.set(n.id, {...n, frame:displayFrame(n.frame)})
    }
    const next = index.get(result.head).frame
    // Compare a replay against the common parent, never its discarded sibling.
    const previous = index.get(index.get(result.head).parent)?.frame
    if (mode !== 'sync' || !sameCursor(result)) {
      draft = ''
      draftAction = undefined
      editDraft = undefined
      failed = undefined
    }
    frame = next
    byId = index
    session = {...result, nodes:[...index.values()]}
    pane = ''
    sel = ''
    hidden = false
    auto = false
    unread = []
    afterBeats = ''
    beats = beatsOf(frame)
    beatIndex = mode === 'rewind' ? beats.length - 1 : 0
    if (mode === 'turn' && previous) {
      const found = frame.bag.find((b) => !previous.bag.some((o) => o.id === b.id))
      const used = frame.bag.find((b) =>
        previous.bag.some((o) => o.id === b.id && b.status !== o.status),
      )
      const bond = frame.edges.find((e, i) => e.label !== previous.edges[i]?.label)
      afterBeats = [
        redoTurn ? '重演完成，原路线已保留在星轨中' : '',
        found ? '获得 · ' + found.name : used ? used.name + ' · ' + used.status : '',
        bond ? '关系 · ' + bond.label : '',
      ]
        .filter(Boolean)
        .join('　✦　')
      unread = ['orbit']
      for (const [key, tab] of [
        ['bag', 'pack'],
        ['people', 'people'],
        ['edges', 'link'],
      ]) {
        if (JSON.stringify(frame[key]) !== JSON.stringify(previous[key])) unread.push(tab)
      }
    }
    if (mode === 'rewind') afterBeats = '已回到「' + frame.scene.title + '」 · 原路线已保留'
    $('#notice').classList.remove('on')
  }
  function wait(mode, redoTurn) {
    $('.veilWait')?.remove()
    for (const el of app.children) el.inert = true
    const message = {
      turn: redoTurn ? '正在重演这一幕…' : '正在演绎下一幕…',
      open: '正在连接舞台…',
      rewind: '正在回到那一幕…',
      sync: '正在同步星轨…',
    }[mode]
    app.insertAdjacentHTML(
      'beforeend',
      `<div class="veilWait" role="status"><div>${ic('star')}${message}${mode === 'turn' ? alt('cancel', '取消') : ''}</div></div>`,
    )
    $('[data-c="cancel"]')?.focus()
  }
  async function run(mode, data, redoTurn) {
    if (pending) return
    clearTimeout(timer)
    auto = false
    cancelled = false
    const playing = mode === 'turn'
    const origin = pane === 'failure' ? failed.origin : { pane, sel }
    // A lost reply may have committed. Check this save before any paid retry.
    pending = playing && failed ? 'sync' : mode
    wait(pending, redoTurn)
    let error
    try {
      if (!api) throw Error('舞台连接暂时不可用，请从星梦剧场重新进入。')
      if (playing && failed) {
        const current = await api.open('free')
        if (!sameCursor(current)) {
          mount(current, 'sync')
          render()
          note('进度已更新，已载入最新一幕，没有再次提交。')
          return
        }
        pending = 'turn'
        wait(pending, redoTurn)
      }
      const result = await (playing
        ? api.turn(data.kind === 'input' ? data : { kind: data.kind, id: data.id, item_id: data.item_id }, redoTurn)
        : mode === 'rewind'
          ? api.restore(data)
          : api.open('free'))
      mount(result, mode, redoTurn)
    } catch (err) {
      error = err
      if (playing) {
        const stopped = err.code === 'CANCELLED' || err.name === 'AbortError'
        const reason = pending === 'sync'
          ? '暂时无法核对存档，行动没有再次提交。'
          : stopped
            ? '已停止等待。重试前会先核对存档。'
            : err.code && err.message ? err.message : '暂时无法确认演出结果。重试前会先核对存档。'
        failed = { action: data, redoTurn, origin, reason, stopped }
        pane = 'failure'
      }
    } finally {
      pending = ''
    }
    if (!frame) {
      app.innerHTML = `<section class="stageError"><div>${ic('orbit')}<h2>暂时无法进入舞台</h2><p>${esc(error?.message || '请检查网络后重试。')}</p><div class="buttons">${alt('exit', '返回剧场', 'back')}${cta('reload', '重新连接')}</div></div></section>`
      return
    }
    if (error?.code === 'STALE_HEAD') pane = 'stale'
    render()
    if (error && !playing && error.code !== 'STALE_HEAD') note(error.message || '请稍后重试。')
  }
  function advance() {
    if (!moreBeats()) return
    beatIndex++
    if (!moreBeats()) auto = false
    render()
  }
  function backdrop() {
    const visual =
      pane === 'explore' && hasExplore()
        ? frame.scene.episode === 2
          ? 'night'
          : 'station'
        : imageClass(shot().visual || frame.scene.visual)
    const art = $('#art')
    // The portrait is a foreground cue, not an instruction to cut back to the station.
    const night = frame.scene.episode === 2
    const atmosphere = frame.canExplore ? '' : ' soft-focus'
    const backdropClass = (night ? 'night harbor-back' : 'station') + atmosphere
    const key = visual + ':' + backdropClass
    if (art.dataset.scene === key) return
    art.dataset.scene = key
    art.innerHTML = isSprite(visual)
      ? `<div class="bg ${backdropClass}"></div><div id="face">${portrait(visual, 'sprite')}</div>`
      : `<div class="bg ${visual === 'station' ? backdropClass : visual}"></div>`
  }
  function rail() {
    return `<nav aria-label="演绎菜单" class="rail">${nav.map(([k, l, t]) => btn(k, `<span>${l}</span>`, k, (pane === k ? 'lit ' : '') + (unread.includes(k) ? 'fresh' : ''), t)).join('')}</nav>`
  }
  function footer() {
    if (moreBeats())
      return `<div class="vfoot"><span class="beatCount">本幕　${beatIndex + 1} / ${beats.length}</span>${btn('auto', auto ? '暂停' : '自动', auto ? 'pause' : 'play', 'textbtn')}<i></i>${alt('last', '看完本幕')}${cta('advance', '继续')}</div>`
    const choices = frame.actions
      .map(([id, label], i) => (i === 0 ? cta('choose:' + id, label) : alt('choose:' + id, label)))
      .join('')
    const multiline = !frame.ending && (frame.actions.length > 2 || frame.actions.some(([, t]) => t.length > 16))
    return `<div class="vfoot${multiline ? ' wide-choices' : ''}">
    ${!frame.ending ? btn('input', '自由介入', 'quill', 'inkbtn') : ''}
    ${hasExplore() ? btn('explore', '探索现场', 'explore', 'textbtn') : ''}
    ${btn('history', '回看', 'history', 'textbtn')}<i></i>
    ${frame.ending ? cta('orbit', '回到星轨', 'orbit') : multiline ? `<div class="choice-set">${choices}</div>` : choices}
  </div>`
  }
  function stage() {
    const c = frame.scene,
      b = shot()
    const silent = !text(b.words).trim()
    const who = silent ? '幕间' : text(b.who) || '旁白'
    const en = silent ? '' : frame.people.find((p) => p.name === who)?.en
    const aside = frame.ending ? '本幕已结束，可从星轨回看。'
      : frame.actions.length ? '这一幕没有对白。请选择接下来的行动。'
      : '这一幕没有对白。你可以自由介入，或从回看中重演。'
    return `<div class="vtop"><div>${mini('cover', 'back', '返回作品页')}<strong>末班车前</strong><em></em>
    <span>第 ${String(c.episode).padStart(2, '0')} 话　${esc(episodes[c.episode] || c.title)}</span>${btn('help', '自由演绎', 'magic', 'modetag')}</div>
    <div>${mini('hide', 'eye', '隐藏界面 · H')}${mini('full', 'full', '全屏 · F')}${mini('settings', 'settings', '演出设置')}</div></div>
    <div class="vlocation">${ic('pin')}${esc(c.place)}<em></em>${esc(c.time)}</div>
    ${moreBeats() ? '' : rail()}
    <div class="speak"><div class="actor">${ic('star')}<span>${esc(who)}</span><small>${esc(en)}</small><i></i></div>
    <div class="prose ${moreBeats() ? 'tappable' : ''}" aria-live="polite">${silent ? '<span class="stage-aside">' + aside + '</span>' : esc(b.words)}</div>${footer()}</div>`
  }
  function explore() {
    if (!hasExplore())
      return `<div class="floatTip">${ic('wind')}<h2>${frame.ending ? '这段旅程已收好' : '此刻没有可调查的线索'}</h2><p>可从星轨返回之前的场景，再探索一次。</p>${cta('orbit', '查看星轨')}</div>`
    return `<div class="vtop"><div>${mini('dismiss', 'back', '返回对话')}<strong>场景探索</strong><em></em>${esc(frame.scene.place)}</div><div>${ic('explore')}　已发现 ${frame.spots.filter((h) => h.found).length} / ${frame.spots.length}</div></div>
   ${frame.spots.map((h) => btn((h.found ? 'pack:' : 'spot:') + h.id, `<i>${ic(h.found ? 'check' : 'star')}</i><span>${esc(h.name)}</span>`, '', 'hot ' + (h.found ? 'found' : ''))).join('')}
   <div class="roamfoot">${alt('dismiss', '返回对话', 'back')}${alt('pack', '随身物品', 'pack')}</div>`
  }
  function placeSpots() {
    if (!frame || pane !== 'explore') return
    const r = frame.scene.episode === 1 ? 1586 / 992 : 1672 / 941,
      w = innerWidth,
      h = innerHeight
    const aw = matchMedia('(max-width:760px) and (orientation:portrait)').matches
      ? w
      : Math.max(w, h * r)
    document.querySelectorAll('.hot').forEach((b, i) => {
      const t = frame.spots[i]
      b.style.left = Math.min(w - 62, Math.max(62, w / 2 + aw * (t.x - 0.5))) + 'px'
      b.style.top = Math.min(h - 126, Math.max(114, h / 2 + (aw / r) * (t.y - 0.5))) + 'px'
    })
  }

  function profile() {
    const p = person(sel) || frame.people[0]
    if (!p)
      return `<div class="bagEmpty"><h2>这一幕暂无人物档案</h2>${cta('dismiss', '回到舞台')}</div>`
    const relation = frame.edges.find((e) => [e.a, e.b].includes(p.id) && [e.a, e.b].includes('me'))
    const highlight = frame.bag.find((t) => t.actions.length)
    return `<div class="pairview"><div class="heroine"><div class="rings"></div>
   ${portrait(p.image, 'standing')}
   <div class="avatars">${frame.people.map((q) => btn('people:' + q.id, portrait(q.image, 'coin'), '', 'pick ' + (q.id === p.id ? 'lit' : ''), q.name)).join('')}</div></div>
   <div class="sheet"><small>${esc(p.en)}　 /　${esc(p.role)}</small><h1>${esc(p.name)}</h1>
    <div class="detail">${ic('pin')}${esc(p.location)}　·　${esc(p.outfit)}</div><blockquote>${esc(p.mood)}</blockquote>
    <h4>${ic('star')} 共同经历</h4>${p.notes.map((t) => `<p class="event">${esc(t)}</p>`).join('') || '<p>你们的故事才刚开始。</p>'}
    <div class="buttons">${relation ? alt('link:' + frame.edges.indexOf(relation), relation.label, 'link') : alt('link', '关系图谱', 'link')}${highlight ? cta('pack:' + highlight.id, '查看' + highlight.name) : alt('pack', '随身物品', 'pack')}</div>
   </div></div>`
  }
  function itemArt({ id, name, icon, owner, status }) {
    if (id === 'ticket')
      return `<div class="vticket"><small>旅 行 票 证　✦　RAIL TICKET</small><strong>${esc(name)}</strong><div>${esc([owner, status].filter(Boolean).join('　·　'))}</div><i></i></div>`
    const art = {
      old: 'go',
      photo: 'summer',
      pose: 'alt',
      bell: 'station',
      clock: 'station',
      camera: 'night',
      light: 'night',
      lift: 'night',
      sea: 'night',
      shot: 'night',
    }
    if (!Object.hasOwn(art, id))
      return `<div class="keepsake-symbol">${ic(icon || 'star')}<div>${esc(name)}</div></div>`
    return `<div class="print ${id}pic"><div class="${art[id]}"></div><span>${esc(name)}</span></div>`
  }
  function item() {
    return frame.bag.find((t) => t.id === sel) || frame.bag.at(-1)
  }
  function pack() {
    const b = item()
    if (!b)
      return `<div class="bagEmpty"><h2>暂时没有随身物品</h2>${hasExplore() ? cta('explore', '探索现场', 'explore') : cta('dismiss', '回到舞台')}</div>`
    return `<div class="pairview"><div class="keepsake"><div class="rings"></div>${itemArt(b)}</div>
    <div class="sheet"><small>NO. ${String(frame.bag.indexOf(b) + 1).padStart(2, '0')}　 /　${esc(b.status)}</small>
    <h2>${esc(b.name)}</h2><div class="detail">${ic('people')}${esc(b.owner)}</div><p>${esc(b.desc)}</p>
    <div class="buttons">${b.actions.length && !frame.ending ? b.actions.map(([k, t], i) => (i ? alt('use:' + k, t, 'send') : cta('use:' + k, t))).join('') : hasExplore() ? alt('explore', '继续探索', 'explore') : alt('dismiss', '回到剧情', 'back')}</div>
    <div class="shelf">${frame.bag.map((a) => btn('pack:' + a.id, `<span>${esc(a.name)}</span>`, a.icon, a === b ? 'lit' : '', a.name)).join('')}</div></div></div>`
  }
  function graph() {
    const prev = byId.get(byId.get(session.head).parent)?.frame.edges
    const i =
      sel !== ''
        ? Number(sel)
        : Math.max(
            0,
            frame.edges.findIndex((t, j) => t.label !== prev?.[j]?.label),
          )
    if (!frame.edges.length)
      return `<div class="bagEmpty"><h2>还没有记录人物关系</h2>${cta('dismiss', '回到舞台')}</div>`
    const e = frame.edges[i] || frame.edges[0]
    const a = person(e.a)
    const b = person(e.b)
    const xy = { me: [19, 73], xia: [50, 17], lin: [81, 73] }
    // The illustrated triangle belongs to the original cast. Use a scrollable
    // relationship list for a changing ensemble, including offstage people.
    if (
      frame.people.length !== 3 ||
      frame.people.some((p) => !Object.hasOwn(xy, p.id)) ||
      frame.edges.some((r) => !person(r.a) || !person(r.b)) ||
      frame.edges.length > 3
    ) {
      const byName = (id) => person(id)?.name || id
      const bonds = frame.edges.map((edge, j) =>
        btn('link:' + j, `<span>${esc(byName(edge.a))}　✧　${esc(byName(edge.b))}</span><b>${esc(edge.label)}</b>`,
          '', 'link-row' + (edge === e ? ' lit' : ''))
      ).join('')
      const profiles = [a, b].filter(Boolean).map(p => alt('people:' + p.id, p.name + '的档案', 'people')).join('')
      return `<div class="pairview graphview ensemble"><div class="bond-list">${bonds}</div>
        <div class="sheet"><small>关系图谱　 /　${i + 1}</small><h2>${esc(byName(e.a))} <span>✧</span> ${esc(byName(e.b))}</h2>
        <h4>${ic('link')}${esc(e.label)}</h4><p>${esc(e.why)}</p><div class="buttons">${profiles}</div></div></div>`
    }
    const lines = frame.edges
      .map(
        ({ a, b }, j) =>
          `<line x1="${xy[a][0]}" y1="${xy[a][1]}" x2="${xy[b][0]}" y2="${xy[b][1]}" class="${i === j ? 'lit' : ''}"/>`,
      )
      .join('')
    const tag = (x, y, h) => `<div class="at" style="left:${x}%;top:${y}%">${h}</div>`
    const people = frame.people
      .map((p) =>
        tag(
          ...xy[p.id],
          btn(
            'people:' + p.id,
            portrait(p.image, 'coin') + `<b>${esc(p.name)}</b>`,
            '',
            'nodebtn ' + ([a, b].includes(p) ? 'lit' : ''),
          ),
        ),
      )
      .join('')
    const labels = frame.edges
      .map((edge, j) => {
        const from = xy[edge.a],
          to = xy[edge.b]
        return tag(
          (from[0] + to[0]) / 2,
          (from[1] + to[1]) / 2,
          btn('link:' + j, esc(edge.label), '', 'bond ' + (i === j ? 'lit' : '')),
        )
      })
      .join('')
    return `<div class="pairview graphview"><div class="skymap"><div class="rings"></div>
    <svg viewBox="0 0 100 100" preserveAspectRatio="none">${lines}</svg>${people}${labels}</div>
    <div class="sheet"><small>BOND　/　0${i + 1}</small><h2>${esc(a.name)} <span>✧</span> ${esc(b.name)}</h2>
    <h4>${ic('link')}${esc(e.label)}</h4><p>${esc(e.why)}</p>
    <div class="buttons">${alt('people:' + b.id, b.name + '的档案', 'people')}${frame.bag.length ? alt('pack', '随身物品', 'pack') : ''}</div></div></div>`
  }
  function wayImage(c) {
    if (c.id === 'share') return 'linzhi'
    if (c.id === 'old') return 'go oldway'
    if (isSprite(c.visual)) return c.visual.slice(0, -1) + ' faceway pos' + c.visual.at(-1)
    return (
      imageClass(c.visual) +
      ' ' +
      (['bell', 'clock', 'light', 'sea', 'camera', 'lift', 'shot', 'flash', 'finish'].includes(c.id)
        ? c.id + 'way'
        : '')
    )
  }
  function trail() {
    const selected = sel || session.head,
      route = new Set(path(selected)),
      visible = new Set(path(session.head)),
      cur = byId.get(selected).frame
    const rows = new Map(),
      branches = new Map(),
      ends = []
    const spacing = 138
    let links = '',
      stars = ''
    for (const node of session.nodes) {
      if (!branches.has(node.branch)) branches.set(node.branch, String(branches.size + 1).padStart(2, '0'))
      const branch = '路线 ' + branches.get(node.branch)
      const prev = rows.get(node.parent),
        col = prev ? prev.col + 1 : 0
      let lane = prev?.lane || 0
      while (ends[lane] >= col) lane++
      ends[lane] = col
      const x = 100 + col * 166,
        y = 81 + lane * spacing
      rows.set(node.id, { x, y, col, lane })
      if (prev)
        links += `<path d="M${prev.x} ${prev.y} C${x - 65} ${prev.y} ${x - 115} ${y} ${x} ${y}" class="${route.has(node) ? 'here' : ''}"/>`
      const c = node.frame.scene
      const current = session.head === node.id
      const card = visible.has(node)
        ? `<i class="${wayImage(c)}">${current ? ic('star') : ''}</i><strong>${esc(c.title)}</strong><span>${current ? '当前 · ' : ''}${esc(c.time)}</span>`
        : `<i class="sideRoute">${ic('branch')}</i><strong>${branch}</strong><span>第 ${esc(node.frame.turn)} 幕</span>`
      const cls = 'way ' + (selected === node.id ? 'lit ' : '') + (route.has(node) ? 'here' : '')
      const title = visible.has(node) ? c.title : branch + ' · 第 ' + node.frame.turn + ' 幕'
      stars += `<div class="at" style="left:${x}px;top:${y}px">${btn('orbit:' + node.id, card, '', cls, title)}</div>`
    }
    const w = 180 + Math.max(...ends) * 166,
      h = 162 + (ends.length - 1) * spacing
    const side = !visible.has(byId.get(selected))
    const branch = '路线 ' + branches.get(byId.get(selected).branch)
    const details = side
      ? '<h3>其他路线</h3><p>回到这一幕后可查看剧情和物品，当前路线会保留。</p>'
      : `<h3>${esc(cur.scene.title)}</h3><p>${esc(cur.scene.place)}　·　${cur.edges.length ? esc(cur.edges[0].label) + '　·　' : ''}物品 ${cur.bag.length} 件</p><p>${esc(cur.scene.words.split('\n')[0] || '本幕无对白')}</p>`
    return `<div class="orbitview"><div class="trailmeta">第 ${esc(cur.turn)} 幕　<span>${branch}${side ? '' : ' · ' + esc(cur.scene.route)}</span></div>
  <div class="starScroll"><div style="position:relative;width:${w}px;height:${h}px"><svg width="${w}" height="${h}">${links}</svg>${stars}</div></div>
  <div class="starfoot"><div>${details}</div>
  <div class="buttons">${side ? '' : alt('export:' + selected, '导出本幕', 'book')}${selected === session.head ? cta('dismiss', frame.ending ? '返回终幕' : '继续演绎') : cta('rewind:' + selected, '回到这一幕', 'history')}</div></div></div>`
  }
  function history() {
    const acts = path(session.head).map((n) => {
      const text = n.action?.text
      const lines = beatsOf(n.frame)
        .map((b) => `<small>${esc(n.frame.scene.time)}　${esc(b.who)}</small><p>${esc(b.words || '本幕无对白')}</p>`)
        .join('')
      return `<section>${text ? `<p>你　${esc(text)}</p>` : ''}${lines}${btn('orbit:' + n.id, '在星轨查看', 'orbit')}</section>`
    })
    const replay = lastAction()
      ? `<div class="replayTools"><span>${ic('branch')} 重演本幕</span>
          ${alt('redo', '原样再演', 'history')}${alt('edit', '编辑上次行动', 'quill')}</div>`
      : ''
    return `<h2>演出回看</h2><div class="log">${acts.join('')}</div>${replay}`
  }
  function suggestions() {
    // A lone navigation cue offers little to write. Only use known hotspot names.
    if (frame.actions.length === 1 && hasExplore()) {
      const nearby = frame.spots.filter((spot) => !spot.found)
      if (nearby.length) return nearby.map(({ id }) => ({ kind: 'spot', id }))
    }
    return frame.actions.map(([id]) => ({ kind: 'action', id }))
  }
  function input() {
    return `<div class="writer"><small>${esc(frame.scene.place)}　/　${esc(frame.scene.time)}</small>
   <h2>这一刻，你想做什么？</h2><textarea maxlength="500" placeholder="说一句话，或写下你的动作…" aria-label="输入你的行动" id="freeinput">${esc(draft)}</textarea>
   <div class="buttons">${suggestions().map((action, i) => alt('suggest:' + i, actionText(action))).join('')}</div>
   <div class="sendline"><span>${esc(api.model)}<br>生成新一幕将消耗星尘</span>${cta('send', '介入剧情', 'send')}</div></div>`
  }
  function replay() {
    const action = lastAction()
    if (!action) return history()
    const edit = pane === 'edit'
    const parent = byId.get(byId.get(session.head).parent).frame
    return `<div class="writer rework">
      <small>第 ${esc(frame.turn)} 幕　/　${esc(frame.scene.title)}</small>
      <h2>${edit ? '编辑上次行动' : '原样再演'}</h2>
      ${edit
        ? `<textarea id="freeinput" maxlength="500" aria-label="编辑上次行动" placeholder="写下新的台词或动作…">${esc(editDraft ?? action.text)}</textarea>`
        : `<p class="attemptText">${esc(action.text)}</p>`}
      <p class="replayNote">${ic('branch')}<span>从「${esc(parent.scene.title)}」另开新路线。原路线保留在星轨中，角色会重新回应。</span></p>
      <div class="sendline"><span>重演成功后按新一幕结算，星尘只扣一次。</span>
      <div class="buttons">${alt('history', '返回')}${cta(edit ? 'send' : 'repeat', '确认重演', 'magic')}</div></div>
    </div>`
  }
  function failure() {
    const title = failed.stopped ? '已停止等待' : failed.redoTurn ? '重演未完成' : '本幕未完成'
    const cost = failed.redoTurn
      ? '原路线保留在星轨中。重演成功后按新一幕结算，星尘只扣一次。'
      : '重试成功后按新一幕结算，星尘只扣一次。'
    return `<div class="rework"><small>行动已暂存</small><h2>${title}</h2>
      <p role="alert">${esc(failed.reason)}</p><p class="attemptText">${esc(actionText(failed.action))}</p>
      <div class="sendline"><span>${cost}</span><div class="buttons">
        ${alt('revise', '修改行动', 'quill')}${cta('retry', '重试', 'history')}
      </div></div></div>`
  }
  function settings() {
    return `<h2>演出设置</h2><p>对话字号</p>
   <div class="buttons">${alt('size', big ? '切换标准字号' : '切换大字号', 'book')}${alt('full', '全屏', 'full')}</div>
   <p>本次演绎使用 ${esc(api.model)}。生成新一幕将消耗星尘。进度自动保存，回档后选另一条路，之前的经历仍可在星轨中找回。</p>
   <div class="buttons">${lastAction() ? alt('history', '回看与重演', 'quill') : ''}${alt('rewind:' + path(session.head)[0].id, '回到第一幕', 'history')}${alt('sync', '同步进度', 'orbit')}${alt('exit', '返回剧场', 'back')}</div>`
  }
  function sheet() {
    switch (pane) {
      case 'people':
        return profile()
      case 'pack':
        return pack()
      case 'link':
        return graph()
      case 'orbit':
        return trail()
      case 'history':
        return history()
      case 'input':
        return input()
      case 'edit':
      case 'redo':
        return replay()
      case 'failure':
        return failure()
      case 'settings':
        return settings()
      case 'stale':
        return `<h2>当前进度有变化</h2><p>请先同步最新的星轨。${failed ? '如需保留这次行动，请在同步前复制下方文字。' : ''}</p>${failed ? `<p class="attemptText">${esc(actionText(failed.action))}</p>` : ''}${cta('sync', '同步进度', 'orbit')}`
      default:
        return `<h2>随时改写这一刻</h2><p>选择「自由介入」，写下你的台词或动作。场景可以探索时，点亮的标记就是可调查的地方。</p>
      <p>在「回看」里可以编辑上次行动或原样再演。重演会开辟新路线，原路线保留在星轨中。原作和自由演绎的进度分别保存。</p>
      <p>自由介入、剧情选择、重演、调查新线索或使用道具会生成新一幕，消耗星尘。回看、查看档案与回档不消耗星尘。</p>${cta('dismiss', '回到舞台')}`
    }
  }

  function render() {
    clearTimeout(timer)
    const exploreNow = pane === 'explore' && hasExplore()
    document.body.className =
      'live' + (big ? ' more' : '') + (exploreNow ? ' roam' : '') + (hidden ? ' clean' : '')
    backdrop()
    app.innerHTML = exploreNow ? explore() : stage()
    if (pane) $('#notice').classList.remove('on')
    if (exploreNow) {
      placeSpots()
      return
    }
    if (pane) {
      const entry = nav.find((t) => t[0] === pane),
        spread = entry && pane !== 'explore'
      const head = spread
        ? `<div class="pagetitle">${ic(entry[0])}${entry[2]}<small>${entry[3]}</small></div>`
        : ''
      const tabs = nav
        .filter((t) => t[0] !== 'explore' || hasExplore())
        .map(([k, l]) => btn(k, l, k, k === pane ? 'lit' : ''))
        .join('')
      const body = pane === 'explore' ? explore() : sheet()
      for (const el of app.children) el.inert = true
      app.insertAdjacentHTML(
        'beforeend',
        `<div class="veal ${spread ? 'spread ' + pane : 'compact'}"><section role="dialog" aria-modal="true" class="folio" aria-label="${entry?.[2] || '演出选项'}">${head}${mini('dismiss', 'x', '关闭')}${body}${spread ? `<div class="tabs">${tabs}</div>` : ''}</section></div>`,
      )
      if (pane === 'input' || pane === 'edit') $('#freeinput').focus()
      else if (pane === 'history') {
        $('.log').scrollTop = $('.log').scrollHeight
        $('.folio .vmini').focus()
      } else if (pane === 'orbit') $('.way.lit').scrollIntoView({ block: 'center', inline: 'center' })
      else if (pane === 'pack') $('.shelf .lit')?.scrollIntoView({ block: 'nearest' })
      else if (['failure', 'stale', 'redo'].includes(pane)) $('.folio .vmini').focus()
    }
    if (!moreBeats() && afterBeats) {
      note(afterBeats)
      afterBeats = ''
    }
    // Auto-advance never starts a paid request.
    if (auto && moreBeats() && !pane && !hidden)
      timer = setTimeout(advance, Math.max(3200, shot().words.length * 110))
  }
  function send() {
    const text = $('#freeinput').value.trim()
    if (!text) {
      $('#freeinput').focus()
      return note('先写下想说的话吧')
    }
    if (pane === 'edit') {
      const action = lastAction()
      if (!action) return
      return run('turn', text === action.text ? action : { kind: 'input', text }, session.head)
    }
    if (draftAction && text === actionText(draftAction)) return run('turn', draftAction)
    return run('turn', { kind: 'input', text })
  }
  function exportFrame(id) {
    if (!path(session.head).some((node) => node.id === id)) return
    const cur = byId.get(id).frame
    // The bridge only supplies player-visible frames.
    const a = document.createElement('a')
    a.download = `末班车前-第${cur.turn}幕.json`
    a.href = URL.createObjectURL(new Blob([JSON.stringify(cur, null, 2)], { type: 'application/json' }))
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 5000)
  }
  function act(cmd, button) {
    const [k, ...rest] = cmd.split(':'),
      v = rest.join(':')
    if (pending) {
      if (pending === 'turn' && !cancelled && (k === 'cancel' || k === 'dismiss')) {
        cancelled = true
        Promise.resolve(api.cancel()).catch(() => {
          cancelled = false
          note('未能确认取消，请同步最新进度。')
        })
      }
      return
    }
    if (k === 'exit') return api ? api.exit() : location.reload()
    if (k === 'reload') return run('open')
    if (!frame) return
    if (hidden) {
      hidden = false
      render()
      return
    }
    if (k === 'auto') {
      auto = !auto
      render()
      return
    }
    if (k === 'full') {
      const promise = document.fullscreenElement
        ? document.exitFullscreen?.()
        : document.documentElement.requestFullscreen?.()
      if (!promise) return note('请使用浏览器全屏功能')
      return promise.catch(() => note('请使用浏览器全屏功能'))
    }
    auto = false
    switch (k) {
      case 'dismiss':
        if (pane === 'failure') {
          pane = failed.origin.pane
          sel = failed.origin.sel
        } else {
          pane = ''
          sel = ''
        }
        break
      case 'edit':
      case 'redo':
        if (!lastAction()) return
        pane = k
        break
      case 'repeat':
        if (pane === 'redo' && lastAction()) return run('turn', lastAction(), session.head)
        return
      case 'retry':
        if (pane === 'failure') return run('turn', failed.action, failed.redoTurn)
        return
      case 'revise':
        if (pane !== 'failure') return
        if (failed.redoTurn) {
          editDraft = actionText(failed.action)
          pane = 'edit'
        } else {
          draft = actionText(failed.action)
          draftAction = failed.action
          pane = 'input'
        }
        break
      case 'advance':
        return advance()
      case 'last':
        beatIndex = beats.length - 1
        break
      case 'cover':
        return api.navigate('original')
      case 'sync':
        return run('sync')
      case 'export':
        return exportFrame(v)
      case 'choose':
        return run('turn', { kind: 'action', id: v })
      case 'spot':
        return run('turn', { kind: 'spot', id: v })
      case 'use':
        return run('turn', { kind: 'item', item_id: item().id, id: v })
      case 'send':
        return send()
      case 'suggest': {
        const f = $('#freeinput')
        draftAction = suggestions()[Number(v)]
        draft = f.value = button.textContent
        f.focus()
        return
      }
      case 'rewind':
        return run('rewind', v)
      case 'size':
        big = !big
        break
      case 'hide':
        hidden = true
        break
      default:
        pane = k
        sel = v
        unread = unread.filter((t) => t !== k)
    }
    render()
  }
  document.addEventListener('input', (e) => {
    if (e.target.id !== 'freeinput') return
    if (pane === 'edit') editDraft = e.target.value
    else draft = e.target.value
  })
  document.addEventListener('click', (e) => {
    if (hidden) return act('hide')
    const button = e.target.closest('[data-c]')
    if (button) return act(button.dataset.c, button)
    if (e.target.classList.contains('veal')) return act('dismiss')
    if (!pending && !pane && moreBeats() && !e.target.closest('.vtop,.vfoot,.vlocation')) act('advance')
  })
  document.addEventListener('keydown', (e) => {
    if (e.isComposing || e.repeat || e.metaKey || e.ctrlKey || e.altKey) return
    if (e.key === 'Escape') {
      act('dismiss')
      return
    }
    if (pending || !frame) return
    if (pane === 'input' && e.key === 'Enter' && !e.shiftKey && e.target.id === 'freeinput') {
      e.preventDefault()
      return send()
    }
    if (pane || e.target.tagName === 'TEXTAREA') return
    const k = e.key.toLowerCase()
    if (k === 'h' || hidden) return act('hide')
    if (k === 'f') return act('full')
    if (k === 'i' && !frame.ending && !moreBeats()) return act('input')
    if ((k === 'arrowright' || (k === ' ' && e.target.tagName !== 'BUTTON')) && moreBeats()) {
      e.preventDefault()
      act('advance')
    }
  })
  window.addEventListener('resize', placeSpots)
  formLights()
  function formLights() {
    document.body.className = 'live'
    $('#art').innerHTML = '<div class="bg summer"></div>'
    $('#dust').innerHTML = Array.from(
      { length: 36 },
      (_, i) =>
        `<i style="left:${(i * 71) % 99}%;top:${(i * 37) % 95}%;animation-delay:-${i * 0.87}s"></i>`,
    ).join('')
  }
  run('open')
})()
