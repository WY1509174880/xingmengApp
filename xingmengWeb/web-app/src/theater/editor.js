import { api as mainApi, API_BASE, apiFetch, jsonReq } from '../api/client'
import { appStore, refreshCards } from '../stores/app'
import liveSamples from './ideas.json'
import Ico from './Icon.vue'
const base = '/api/v1/ai-studio/theater/'
const api = (path, body) => (body ? jsonReq(base + path, 'POST', body) : apiFetch(base + path))
const clone = (o) => JSON.parse(JSON.stringify(o)),
  uid = () => Math.random().toString(36).slice(2, 11)
function art(k) {
  if (!k) return ''
  if (/^\/(api|uploads)\//.test(k)) return API_BASE + k
  if (k.startsWith('/') || /^https?:/.test(k)) return k
  if (['station', 'sky', 'port', 'woods'].includes(k)) return '/' + k + '.png'
  if (['summer', 'night', 'alt', 'surprise', 'cast', 'looks'].includes(k))
    return '/theater-assets/' + k + '.png'
  return '/studio-art/' + k + '.jpg'
}
const bg = (k, p = 'center') => ({ backgroundImage: 'url("' + art(k) + '")', backgroundPosition: p })

function makeRole([name, job, bio, wish, secret, look, img]) {
  return { id: uid(), name, job, bio, wish, secret, look, img, know: [] }
}
function blank() {
  return {
    id: uid(),
    title: '',
    outline: '',
    genre: '恋爱',
    cover: 'sky',
    cast: [],
    nodes: [],
    assets: [],
    evidence: [],
    step: 1,
    made: '',
    confirmed: false,
    log: [],
    status: '草稿',
    format: 'xm.theater.2',
  }
}
const genres = [
  '恋爱',
  '侦探',
  '恐怖',
  '青春恋爱',
  '悬疑推理',
  '惊悚恐怖',
  '奇幻冒险',
  '都市日常',
  '科幻未来',
  '古风仙侠',
  '其他',
]
const covers = [
  'summer',
  'surprise',
  'night',
  'station',
  'port',
  'woods',
  'sky',
  'G0',
  'G2',
  'G3',
  'G5',
  'detective',
  'lawyer',
  'exec',
  'pianist',
  'doctor',
  'immortal',
  'queen',
]
const names = ['创意大纲', '剧情树', '角色设定', '演出素材', '自由试演']
function hashTree(p) {
  return JSON.stringify([p.title, p.outline, p.genre, p.cast.map((t) => t.name)])
}
function layout(nodes) {
  const index = Object.fromEntries(nodes.map((n) => [n.id, n])),
    ranks = {},
    lane = {},
    edges = []
  nodes.forEach((n) => (ranks[n.id] = 0))
  for (let t = 0; t < nodes.length; t++)
    for (const n of nodes)
      for (const c of n.choices) if (index[c.to]) ranks[c.to] = Math.max(ranks[c.to], 1 + ranks[n.id])
  for (let n of nodes) (lane[ranks[n.id]] ??= []).push(n)
  let cols = Object.keys(lane).length,
    rows = Math.max(2, ...Object.values(lane).map((q) => q.length))
  const height = rows * 200 + 30,
    width = cols * 213 + 12
  let pos = {}
  for (let arr of Object.values(lane))
    arr.forEach(
      (n, i) =>
        (pos[n.id] = { x: 25 + 213 * ranks[n.id], y: height / 2 - 67 + (i - (arr.length - 1) / 2) * 200 }),
    )
  for (let n of nodes)
    for (let c of n.choices) {
      let a = pos[n.id],
        z = pos[c.to]
      if (!z) continue
      let x = a.x + 160,
        y = a.y + 67,
        mid = (x + z.x) / 2,
        end = z.y + 67
      edges.push({
        d: 'M' + x + ',' + y + ' C' + mid + ',' + y + ' ' + mid + ',' + end + ' ' + z.x + ',' + end,
        from: n.id,
        to: c.to,
      })
    }
  return { pos, width, height, edges }
}

const studioSlots = ['a', 'b', 'a2', 'b2', 'alt', 'p0', 'p1', 'p2', 'cover', 'peak', 'end1', 'end2']
function cardFrom(source, ready = true) {
  const { plan, id } = source,
    { idea, book, cast } = plan
  const p = {
    ...blank(),
    ...idea,
    evidence: clone(idea.evidence || []),
    source: ready ? id : null,
    truth: book.truth,
    places: clone(book.places),
    confirmed: ready,
    step: ready ? 1 : 2,
    cover: 'sky',
  }
  if (!genres.includes(p.genre)) genres.unshift(p.genre)
  const img = (k) => (ready ? 'live-' + id + '-' + k : 'sky')
  p.cover = img('cover')
  p.cast = cast.map((x, i) => ({ ...x, id: 'ab'[i], img: img('ab'[i]), know: [] }))
  p.nodes = book.nodes.map((n, i) => {
    const key =
      i === 0
        ? 'cover'
        : n.peak
          ? 'peak'
          : i === book.nodes.length - 2
            ? 'end1'
            : i === book.nodes.length - 1
              ? 'end2'
              : 'p' + n.place
    return {
      ...n,
      id: 'n' + i,
      place: book.places[n.place].name,
      who: p.cast[n.speaker].id,
      cg: n.peak,
      slot: key,
      img: img(key),
      choices: n.choices.map((c) => ({ ...c, to: 'n' + c.to })),
    }
  })
  p.assets = studioSlots.map((slot, i) => {
    const node = p.nodes.find((n) => n.slot === slot),
      ref = i < 5 ? 'ab'[i % 2] : i < 8 ? '' : node?.id
    const type = i < 5 ? '立绘' : i < 8 ? '场景' : i < 10 ? '关键 CG' : '结局 CG'
    const name =
      i < 5
        ? cast[i % 2].name + ' · ' + ['定妆', '定妆', '动作与神情', '动作与神情', '备用衣装'][i]
        : i < 8
          ? book.places[i - 5].name
          : node.title
    return {
      key: slot,
      ref,
      type,
      name,
      img: img(slot),
      tile: -1,
      done: ready,
      enabled: true,
      review: '待审核',
      rev: 0,
      note: '',
    }
  })
  p.made = hashTree(p)
  return p
}
function toPlan(p) {
  const cast = p.cast.map(({ img, id, know, ...a }) => ({
    ...a,
    alsoKnow: know.map((k) => p.cast.find((x) => x.id === k)?.name),
  }))
  const nodes = p.nodes.map((n) => ({
    id: n.id,
    image: n.img,
    cut: n.cut,
    mood: n.mood,
    location: n.place,
    title: n.title,
    slot: n.slot,
    place: p.places.findIndex((x) => x.name === n.place),
    speaker: p.cast.findIndex((x) => x.id === n.who),
    text: n.text,
    line: n.line,
    shot: n.shot || n.text,
    peak: !!n.cg,
    choices: n.choices.map((c) => ({ label: c.label, to: p.nodes.findIndex((x) => x.id === c.to) })),
  }))
  return {
    evidence: p.evidence.map(({ name, fact }) => ({ name, fact })),
    idea: { title: p.title, outline: p.outline, genre: p.genre },
    book: { nodes, truth: p.truth, people: cast.map((x) => x.name), places: p.places, theme: p.title },
    cast,
  }
}
function rowOf(p, t, prior) {
  return {
    id: p.nodes[t.anchor]?.id || prior?.id || p.nodes[0].id,
    user: t.user || '',
    off: t.anchor < 0,
    who: p.cast[t.speaker].id,
    narration: t.narration,
    line: t.line,
    t,
  }
}

async function readRef(src) {
  const url = art(src)
  if (!url) throw Error('请先准备参考图')
  const res = await fetch(url, { credentials: 'omit' })
  if (!res.ok) throw Error('参考图加载失败')
  const blob = await res.blob()
  if (blob.size > 10 * 1024 * 1024) throw Error('参考图过大')
  return new Promise((resolve, reject) => {
    let r = new FileReader()
    r.onload = () => resolve(r.result)
    r.onerror = () => reject(Error('参考图读取失败'))
    r.readAsDataURL(blob)
  })
}
export function createEditor() {
  const owner = appStore.user.id
  const key = 'xm-theater-2-' + owner,
    db = new Promise((res, rej) => {
      const op = indexedDB.open(key, 2)
      op.onupgradeneeded = () => {
        for (let n of ['projects', 'clips'])
          if (!op.result.objectStoreNames.contains(n))
            op.result.createObjectStore(n, n === 'projects' ? { keyPath: 'id' } : undefined)
      }
      op.onsuccess = () => res(op.result)
      op.onerror = () => rej(op.error)
    })
  async function store(op, value) {
    const b = await db
    return new Promise((ok, no) => {
      const t = b.transaction('projects', op === 'getAll' ? 'readonly' : 'readwrite')
      const r = t.objectStore('projects')[op](value)
      t.oncomplete = () => ok(r.result)
      t.onabort = () => no(t.error)
      t.onerror = () => no(t.error)
    })
  }

  const events = new AbortController()
  const valid = () => !events.signal.aborted && appStore.user.id === owner
  const titles = {
    clues: '物证原件',
    visual: '演出设置',
    movie: '结局短片',
    help: '关于剧场工坊',
    library: '我的作品',
    ideas: '选择灵感示例',
    pick: '选择画面',
    big: '封面预览',
    quick: '出场人物',
    inspire: '润色大纲',
    rewrite: '改写本幕',
    bio: '补全人物档案',
    branch: '添加互动分支',
    appear: '分配出场',
    confirm: '确认操作',
    inspect: '素材对照',
    addAsset: '添加素材',
    jump: '选择试演起点',
    history: '试演回溯',
    props: '道具互动',
    publish: '完成剧场卡',
    queue: '作品审核',
    done: '作品已保存',
  }
  const wait = (t) => new Promise((ok) => setTimeout(ok, t))
  let toastTimer,
    saveTimer,
    action,
    spin = 0,
    session = 0
  const options = {
    components: { Ico },
    data() {
      return {
        titles,
        catalog: liveSamples,
        cloud: [],
        phase: '',
        elapsed: 0,
        lockedArt: true,
        retryShot: null,
        syncing: false,
        imageReady: false,
        ai: false,
        thinking: false,
        moods: ['定妆', '动作与神情', '备用衣装'],
        visualId: '',
        videoSrc: '',
        cut: false,
        names,
        genres,
        covers,
        p: cardFrom(liveSamples[0]),
        wide: false,
        saved: '本机草稿',
        review: false,
        busy: '',
        ready: false,
        switching: false,
        modal: '',
        notice: '',
        selected: '',
        focusRole: '',
        list: false,
        zoom: 1,
        past: [],
        drag: null,
        libraryItems: [],
        draft: {},
        imageTarget: '',
        preview: '',
        styles: ['细腻情感', '增加悬念', '简短直接'],
        flavor: '细腻情感',
        instruction: '',
        proposal: '',
        turn: 0,
        branch: {},
        question: '',
        filter: '全部',
        making: false,
        onlyPending: false,
        asset: null,
        extra: {},
        waiting: false,
        utter: '',
        prop: '',
        queue: [],
      }
    },
    computed: {
      visualNode() {
        return this.getNode(this.visualId)
      },
      node() {
        return this.getNode(this.selected) || this.p.nodes[0]
      },
      graph() {
        return layout(this.p.nodes)
      },
      endings() {
        return this.p.nodes.filter((n) => !n.choices.length).length
      },
      destinations() {
        return this.p.nodes.filter((n) => !this.reach(n.id).has(this.node.id))
      },
      actor() {
        return this.role(this.focusRole) || this.p.cast[0]
      },
      appears() {
        return this.p.nodes.filter((n) => n.who === this.actor?.id)
      },
      done() {
        return this.p.assets.filter((a) => a.done).length
      },
      pending() {
        return this.p.assets.filter((a) => a.enabled && (!a.done || a.review !== '通过'))
      },
      buckets() {
        const groups = new Map()
        for (const a of this.p.assets) {
          if (
            (this.filter !== '全部' && this.filter !== a.type) ||
            (this.onlyPending && this.review && !this.pending.includes(a))
          )
            continue
          const title = a.type === '立绘' ? (this.role(a.ref)?.name || '自定义') + ' · 立绘' : a.type
          if (!groups.has(title)) groups.set(title, { name: title, items: [] })
          groups.get(title).items.push(a)
        }
        return [...groups.values()]
      },
      frame() {
        return this.p.log.at(-1) || {}
      },
      current() {
        return this.getNode(this.frame.id)
      },
      live() {
        return this.p.assets
          .filter((a) => a.done && a.enabled)
          .slice()
          .reverse()
      },
      stageImg() {
        return (
          this.frame.img ||
          this.live.find((a) => a.manual && a.ref === this.current?.id)?.img ||
          this.current?.img ||
          this.p.cover
        )
      },
      availableClues() {
        return this.p.evidence.filter(
          (e) => this.p.step !== 5 || !e.node || this.p.log.some((row) => row.id === e.node && !row.off),
        )
      },
      sprite() {
        if (this.frame.img || !this.current?.slot?.startsWith('p')) return null
        let a = this.frame.who
        return (
          this.live.find(
            (x) => x.key === (this.current.mood === 2 ? 'alt' : this.current.mood === 1 ? a + '2' : a),
          ) || this.live.find((x) => x.key === a)
        )
      },
      designKey() {
        return JSON.stringify([
          this.p.evidence,
          this.p.title,
          this.p.genre,
          this.p.outline,
          this.p.cover,
          this.p.nodes,
          this.p.cast,
          this.p.assets.map((a) => [a.key, a.enabled, a.rev, a.done, a.custom, a.img, a.review]),
        ])
      },
    },
    watch: {
      designKey() {
        if (this.ready && !this.switching) {
          this.p.status = '草稿'
          this.p.note = ''
          this.p.queue = null
        }
      },
      p: {
        deep: true,
        handler() {
          if (!this.ready) return
          this.saved = '保存中'
          clearTimeout(saveTimer)
          saveTimer = setTimeout(() => this.save(), 350)
        },
      },
      'p.step'(a, b) {
        if (b === 5) {
          this.cut = false
          this.wide = false
          this.waiting = false
          session++
        }
        if (b === 4) this.stopArt()
        if (a === 2) this.$nextTick(() => this.fit())
        window.scrollTo(0, 0)
      },
      list(v) {
        if (!v) this.$nextTick(() => this.fit())
      },
      flavor() {
        this.proposal = ''
      },
      instruction() {
        this.proposal = ''
      },
    },
    async mounted() {
      try {
        let all = await store('getAll')
        if (all.length) this.p = all.sort((a, b) => b.projectAt - a.projectAt)[0]
        else this.p.id = 'trial-R'
      } catch {
        this.saved = '仅本页保存'
      }
      await this.$nextTick()
      this.ready = true
      await this.config()
      if (this.p.step === 2) this.fit()
      const opts = { signal: events.signal }
      window.addEventListener(
        'resize',
        () => {
          if (this.p.step === 2) this.fit()
        },
        opts,
      )
      window.addEventListener('pagehide', () => this.save(), opts)
    },
    beforeUnmount() {
      this.save()
      session++
      events.abort()
      clearTimeout(toastTimer)
      if (this.videoSrc) URL.revokeObjectURL(this.videoSrc)
    },
    methods: {
      art,
      bg,
      num: (i) => String(i).padStart(2, '0'),
      role(id) {
        return this.p.cast.find((x) => x.id === id)
      },
      getNode(id) {
        return this.p.nodes.find((n) => n.id === id)
      },
      async config() {
        try {
          const cfg = await api('config')
          this.review = cfg.enabled
          this.ai = cfg.ai
          this.imageReady = cfg.image
          return true
        } catch {
          this.toast('制卡服务未连接，仍可编辑本机草稿')
          return false
        }
      },
      toast(t) {
        this.notice = t
        clearTimeout(toastTimer)
        toastTimer = setTimeout(() => (this.notice = ''), 3000)
      },
      async save() {
        clearTimeout(saveTimer)
        if (!this.ready) return
        try {
          const snap = clone(this.p)
          snap.projectAt = Date.now()
          await store('put', snap)
          this.saved = '已保存至本机'
          return true
        } catch {
          this.saved = '仅本页保存'
          return false
        }
      },
      open(m) {
        this.notice = ''
        this.modal = m
        if (['inspire', 'bio', 'rewrite'].includes(m)) {
          this.turn = 0
          this.instruction = ''
          this.proposal = ''
        }
        if (m === 'addAsset') this.extra = { type: '场景', name: '', ref: '' }
        this.$nextTick(() => {
          let d = this.$refs.modal
          if (!d.open) d.showModal()
          d.scrollTop = 0
        })
      },
      close() {
        if (this.videoSrc) {
          URL.revokeObjectURL(this.videoSrc)
          this.videoSrc = ''
        }
        this.$refs.modal.close()
        this.modal = ''
      },
      escape() {
        if (this.modal) this.close()
        else this.wide = false
      },
      ask(q, fn) {
        action = fn
        this.question = q
        this.open('confirm')
      },
      answer() {
        this.close()
        action?.()
      },
      async library() {
        if (!(await this.save())) {
          this.toast('本地存储不可用，请先导出作品')
          this.libraryItems = [this.p]
        } else this.libraryItems = (await store('getAll')).sort((a, b) => b.projectAt - a.projectAt)
        this.open('library')
        try {
          this.cloud = await api('projects')
        } catch {
          this.toast('云草稿暂不可用')
        }
      },
      async start() {
        await this.save()
        this.load(blank())
      },
      async sample(s) {
        await this.save()
        this.load(cardFrom(clone(s)))
      },
      load(item) {
        this.retryShot = null
        this.switching = true
        this.$nextTick(() => this.$nextTick(() => (this.switching = false)))
        this.stopArt()
        session++
        this.cut = false
        this.waiting = false
        this.utter = ''
        this.close()
        this.p = clone(item)
        this.filter = '全部'
        this.focusRole = ''
        this.selected = ''
        this.past = []
        this.wide = false
        this.list = false
        this.onlyPending = false
        this.save()
        this.$nextTick(() => this.fit())
      },
      download() {
        const a = document.createElement('a'),
          url = URL.createObjectURL(
            new Blob([JSON.stringify({ ...this.p }, null, 2)], { type: 'application/json' }),
          )
        a.href = url
        a.download = (this.p.title || '剧场') + '.json'
        a.click()
        setTimeout(() => URL.revokeObjectURL(url), 5000)
      },
      visual(n) {
        if (!n) return
        this.visualId = n.id
        this.open('visual')
      },
      async uploadClip(e) {
        let file = e.target.files?.[0]
        e.target.value = ''
        if (!file) return
        if (!['video/mp4', 'video/webm'].includes(file.type) || file.size > 80 * 1024 * 1024)
          return this.toast('请选择 80 MB 内的 MP4 或 WebM')
        const node = this.visualNode,
          src = URL.createObjectURL(file)
        try {
          const ok = await new Promise((resolve) => {
            const probe = document.createElement('video')
            let timer = setTimeout(() => resolve(false), 8000)
            const result = (flag) => {
              clearTimeout(timer)
              resolve(flag)
            }
            probe.onloadedmetadata = () => result(probe.videoWidth > 0)
            probe.onerror = () => result(false)
            probe.preload = 'metadata'
            probe.src = src
          })
          if (!ok) return this.toast('无法读取视频，请检查文件是否损坏或更换编码')
        } finally {
          URL.revokeObjectURL(src)
        }
        if (this.visualNode !== node || this.modal !== 'visual') return
        try {
          const b = await db,
            id = uid()
          await new Promise((ok, no) => {
            let tx = b.transaction('clips', 'readwrite')
            tx.objectStore('clips').put(file, id)
            tx.oncomplete = ok
            tx.onabort = no
            tx.onerror = no
          })
          node.clip = { name: file.name, id }
          this.toast('短片已保存在本机')
        } catch {
          this.toast('视频未保存，请检查浏览器可用空间')
        }
      },
      async movie() {
        try {
          const b = await db,
            clip = this.visualNode.clip
          let blob = await new Promise((ok, no) => {
            let req = b.transaction('clips').objectStore('clips').get(clip.id)
            req.onsuccess = () => ok(req.result)
            req.onerror = no
          })
          this.videoSrc = URL.createObjectURL(blob)
          this.open('movie')
        } catch {
          this.toast('找不到本机短片，请重新选择')
        }
      },
      big(k) {
        this.preview = k
        this.open('big')
      },
      pick(t) {
        this.imageTarget = t
        this.open('pick')
      },
      async upload(e) {
        const f = e.target.files[0]
        e.target.value = ''
        if (!f) return
        if (!['image/webp', 'image/png', 'image/jpeg'].includes(f.type) || f.size > 5 * 1024 * 1024)
          return this.toast('请选择 5 MB 以内的 JPG、PNG 或 WebP')
        this.busy = '正在上传图片…'
        try {
          const r = await mainApi.uploadImage(f, 'theater')
          if (valid()) this.setImage(r.url)
        } catch (e) {
          this.toast(e.message)
        } finally {
          this.busy = ''
        }
      },
      setImage(k) {
        const t = this.imageTarget
        if (typeof t === 'object') {
          t.img = k
          return this.open('clues')
        }
        if (t === 'cut') {
          this.visualNode.cut = k
          return this.open('visual')
        }
        if (t === 'quick') {
          this.draft.img = k
          return this.open('quick')
        }
        if (t === 'cover') {
          const a = this.p.assets.find((x) => x.key === 'cover')
          if (a) this.bindImg(a, k)
          this.p.cover = k
          if (this.p.nodes.length) this.p.nodes[0].img = k
        }
        if (t === 'node') {
          this.remember()
          this.node.img = k
        }
        if (t === 'actor') {
          this.actor.img = k
          const a = this.p.assets.find((x) => x.key === this.actor.id)
          if (a) this.bindImg(a, k)
        }
        if (t === 'asset') {
          Object.assign(this.asset, {
            img: k,
            custom: true,
            review: '待审核',
            tile: -1,
            done: true,
            note: '',
          })
          this.bindImg(this.asset, k)
          return this.open('inspect')
        }
        if (t === 'extra') {
          this.p.assets.unshift({
            ...this.extra,
            key: uid(),
            custom: true,
            manual: true,
            tile: -1,
            img: k,
            review: '待审核',
            done: true,
            enabled: true,
            rev: 0,
            note: '',
          })
          this.filter = '全部'
          this.onlyPending = false
        }
        this.close()
      },
      quickRole(x) {
        this.draft = x ? clone(x) : makeRole(['', '', '', '', '', '', 'sky'])
        this.open('quick')
      },
      saveRole() {
        if (!this.draft.name) return this.toast('先填角色姓名')
        const a = this.role(this.draft.id)
        if (a) Object.assign(a, this.draft)
        else this.p.cast.push(clone(this.draft))
        this.focusRole = this.draft.id
        this.close()
      },
      async compose(force = false) {
        if (!this.p.title || !this.p.outline.trim()) return this.toast('请写下作品名称和一段创意')
        if (this.p.nodes.length) {
          if (!force && hashTree(this.p) === this.p.made) {
            this.p.step = 2
            return
          }
          if (this.p.nodes.some((n) => n.locked)) return this.toast('已保留锁定的剧本，可解锁后整体重写')
          return this.writeTree()
        }
        await this.writeTree()
      },
      go(n) {
        if (n === 1) {
          this.p.step = 1
          return
        }
        if (!this.p.nodes.length) {
          if (n === 2) return this.compose()
          return this.toast('先让 AI 编剧生成剧情树')
        }
        if (n > 2 && !this.validTree()) return
        if (n > 2 && this.p.cast.some((x) => !x.name.trim())) return this.toast('请为每位角色填写姓名')
        if (n > 2 && this.p.step === 1 && hashTree(this.p) !== this.p.made) return this.compose()
        if (n > 2 && !this.p.confirmed && n !== 3 && this.p.step !== 5)
          return this.toast('请先在剧情树中确认剧本')
        if (n === 4 && this.p.step === 5) this.p.confirmed = true
        if (n === 3) {
          this.p.confirmed = true
          this.p.made = hashTree(this.p)
        }
        if (n === 4) this.prepare()
        if (n === 5) {
          this.prepare()
          return this.play(this.p.nodes[0].id)
        }
        this.p.step = n
      },
      validTree() {
        if (
          this.p.nodes.some(
            (n) => !n.title.trim() || !n.place.trim() || n.choices.some((q) => !q.label.trim()),
          )
        ) {
          this.toast('节点标题、地点和选项不能留空')
          return false
        }
        return true
      },
      confirmTree() {
        this.go(3)
      },
      kind(n) {
        return n === this.p.nodes[0]
          ? '开场'
          : !n.choices.length
            ? '结局'
            : n.choices.length > 1
              ? '抉择'
              : n.cg
                ? '关键 CG'
                : '剧情'
      },
      editNode(id) {
        this.selected = id
        this.p.step = 2
        this.list = false
        this.$nextTick(() => this.fit())
      },
      fit() {
        let el = this.$refs.plot
        if (!el) return
        this.zoom = Math.max(
          el.clientWidth < 540 ? 0.8 : 0.54,
          Math.min(1.22, (el.clientWidth - 16) / this.graph.width, (el.clientHeight - 8) / this.graph.height),
        )
      },
      pan(e) {
        if (e.target.closest('button')) return
        let el = this.$refs.plot
        el.setPointerCapture(e.pointerId)
        this.drag = { x: e.clientX + el.scrollLeft, y: e.clientY + el.scrollTop }
      },
      move(e) {
        if (this.drag) {
          this.$refs.plot.scrollLeft = this.drag.x - e.clientX
          this.$refs.plot.scrollTop = this.drag.y - e.clientY
        }
      },
      remember(e) {
        if (e && !['TEXTAREA', 'INPUT'].includes(e.target.tagName)) return
        let prev = JSON.stringify(this.p.nodes)
        if (this.past.at(-1) !== prev) this.past.push(prev)
        if (this.past.length > 24) this.past.shift()
      },
      undo() {
        while (this.past.length) {
          let item = this.past.pop()
          if (item !== JSON.stringify(this.p.nodes)) {
            this.p.nodes = JSON.parse(item)
            this.p.log = []
            this.$nextTick(() => this.fit())
            break
          }
        }
      },
      reach(start) {
        let todo = [start],
          seen = new Set()
        while (todo.length) {
          let id = todo.pop()
          if (seen.has(id)) continue
          seen.add(id)
          this.getNode(id)?.choices.forEach((x) => todo.push(x.to))
        }
        return seen
      },
      newBranch() {
        if (this.node.locked) return this.toast('请先解锁节点')
        this.branch = { label: '', to: '', title: '', text: '' }
        this.open('branch')
      },
      addBranch() {
        let q = this.branch
        if (!q.label.trim()) return this.toast('请填写选项文案')
        this.remember()
        let n = this.node,
          id = q.to || uid()
        if (!q.to)
          this.p.nodes.push({
            id,
            title: q.title || q.label,
            place: n.place,
            img: n.img,
            who: n.who,
            text: q.text || q.label,
            line: '接下来，你想怎么做？',
            cg: false,
            choices: [],
            locked: false,
            ...q.fromTrial,
          })
        n.choices.push({ label: q.label, to: id })
        this.close()
        if (!q.to) this.selected = id
        this.$nextTick(() => this.fit())
      },
      modify(fn) {
        let old = clone(this.p.nodes)
        fn()
        let keep = this.reach(this.p.nodes[0].id),
          lost = this.p.nodes.filter((n) => !keep.has(n.id))
        let next = this.p.nodes.filter((n) => keep.has(n.id))
        this.p.nodes = old
        if (lost.some((n) => n.locked)) return this.toast('操作会移除锁定节点，请先解锁')
        let apply = () => {
          this.remember()
          this.p.nodes = next
          this.p.log = []
          this.$nextTick(() => this.fit())
        }
        if (lost.length)
          this.ask(
            '将移除 ' + lost.length + ' 个不再相连的节点，包括「' + lost[0].title + '」。可在画布上撤销。',
            apply,
          )
        else apply()
      },
      relink(q, e) {
        let dest = e.target.value
        e.target.value = q.to
        this.modify(() => (q.to = dest))
      },
      unlink(i) {
        this.modify(() => this.node.choices.splice(i, 1))
      },
      askDelete(t) {
        if (t === 'node') {
          let id = this.node.id
          if (this.p.nodes.some((n) => n.locked && n.choices.some((q) => q.to === id)))
            return this.toast('上游节点已锁定')
          this.modify(() => this.p.nodes.forEach((n) => (n.choices = n.choices.filter((q) => q.to !== id))))
          return
        }
        const id = this.actor.id
        if (this.p.nodes.length) return this.toast('双人剧本需保留两位主演，可直接修改人物档案')
        if (this.appears.some((n) => n.locked)) return this.toast('该角色仍在锁定的节点中')
        this.ask('移除「' + this.actor.name + '」后，其台词会交给旁白。', () => {
          this.p.cast = this.p.cast.filter((x) => x.id !== id)
          for (const x of this.p.cast) x.know = x.know.filter((i) => i !== id)
          this.p.nodes.forEach((n) => {
            if (n.who === id) n.who = ''
          })
          this.past = []
        })
      },
      applyProposal() {
        if (this.modal === 'rewrite') {
          this.remember()
          this.node.text = this.proposal
        } else if (this.modal === 'inspire') this.p.outline = this.proposal
        else {
          let a = this.actor
          a.bio = this.proposal
          a.job ||= '故事中的同行者'
          a.look ||= '沿用参考原画的发型、眼睛与服饰'
          a.wish ||= '在分别前说出自己的真实心意。'
        }
        this.close()
      },
      tally(k) {
        return this.p.assets.filter((a) => a.type === k).length
      },
      tile(a) {
        return a.tile >= 0
          ? { ...bg(a.img, a.tile * 50 + '% center'), backgroundSize: '300% 100%' }
          : { ...bg(a.img, a.type === '立绘' ? 'center 22%' : 'center'), backgroundSize: a.crop || 'cover' }
      },
      original(a) {
        return this.role(a.ref)?.img || this.getNode(a.ref)?.img || this.p.cover
      },
      stopArt() {
        spin++
        this.making = false
      },
      inspect(a) {
        this.asset = a
        this.open('inspect')
      },
      nextArt() {
        let l = this.p.assets
        this.inspect(l[(l.indexOf(this.asset) + 1) % l.length])
      },
      addAsset() {
        if (!this.extra.name.trim() || !this.extra.ref) return this.toast('请填写名称并选择位置')
        this.pick('extra')
      },
      comment(ok) {
        if (!ok && !this.asset.note.trim()) return this.toast('请写下需要修改的地方')
        this.asset.review = ok ? '通过' : '退回'
        this.toast(ok ? '素材已通过' : '已退回，换图后重新审核')
      },
      act(n, user = '') {
        return { id: n.id, narration: n.text, line: n.line, user, who: n.who, off: false }
      },
      play(id) {
        let n = this.getNode(id)
        if (!n) return
        this.close()
        this.stopArt()
        this.prepare()
        session++
        this.waiting = false
        this.retryShot = null
        this.utter = ''
        this.cut = !!n.cut
        this.p.log = [this.act(n)]
        this.p.step = 5
      },
      choose(c) {
        this.cut = !!this.getNode(c.to)?.cut
        this.retryShot = null
        this.p.log.push(this.act(this.getNode(c.to), c.label))
        this.utter = ''
      },
      rewind(i) {
        this.retryShot = null
        session++
        this.waiting = false
        this.p.log.splice(i + 1)
        this.utter = ''
        this.close()
      },
      restart() {
        this.ask('将清空当前试演路线，从开场重新开始。剧本和素材都会保留。', () =>
          this.play(this.p.nodes[0].id),
        )
      },
      backToStory() {
        let index = this.p.log.findLastIndex((v) => !v.off)
        this.p.log.push({ ...this.p.log[index], user: '回到原剧情' })
      },
      useProp() {
        if (!this.prop.trim()) return
        let k = this.prop
        this.close()
        this.prop = ''
        this.utter = '我把' + k + '递给你。'
        this.speak(k)
      },
      batch() {
        const list = this.p.assets.filter(
          (a) =>
            a.enabled &&
            a.done &&
            a.review === '待审核' &&
            (this.filter === '全部' || a.type === this.filter),
        )
        if (!list.length) return this.toast('当前没有待审核的已生成素材')
        this.ask(
          '确认已经核对过当前分类的 ' + list.length + ' 张画面，并将它们标记为通过？退回的素材仍需单独处理。',
          () => {
            list.forEach((a) => (a.review = '通过'))
            this.toast('已通过 ' + list.length + ' 张画面')
          },
        )
      },
      capture() {
        let f = this.frame,
          n = this.current
        if (n.locked) return this.toast('当前节点已锁定，请先在剧情树解锁')
        this.editNode(n.id)
        this.branch = {
          label: f.user.slice(0, 36),
          title: '自由分支 ' + (n.choices.length + 1),
          to: '',
          text: f.narration,
          fromTrial: { line: f.line, who: f.who, img: f.img },
        }
        this.open('branch')
      },
      addClue() {
        this.p.evidence.push({ id: uid(), node: '', name: '', fact: '', img: '' })
      },
      async loadRemote(it) {
        try {
          const r = await mainApi.studioDetail(it.id)
          const project = r.draft
          if (project.format !== 'xm.theater.2' || !Array.isArray(project.nodes))
            throw Error('此草稿版本无法读取')
          await this.save()
          this.load({ ...project, id: uid(), project: it.id, target: r.target, step: r.step })
        } catch (e) {
          this.toast(e.message)
        }
      },
      async syncCloud(silent = false) {
        if (this.syncing || !valid()) return false
        this.syncing = true
        const p = this.p
        try {
          const data = clone(p)
          data.log = []
          for (const n of data.nodes) delete n.clip
          if (data.step === 5) data.step = 4
          if (!p.project) p.project = (await mainApi.createStudioProject(data, 'standard_12')).id
          if (!valid()) return false
          await mainApi.saveProject(p.project, {
            current_step: data.step,
            draft_json: data,
            anchor_image_url: p.cover,
            ...(p.target ? { target_card_id: p.target } : {}),
          })
          await this.save()
          if (!silent) this.toast('已保存云草稿')
          return true
        } catch (e) {
          this.toast(e.message)
          return false
        } finally {
          this.syncing = false
        }
      },
      async finish() {
        if (this.syncing || this.busy || !this.validTree()) return
        if (this.p.evidence.some((e) => e.node && !this.getNode(e.node)))
          return this.toast('物证对应的节点已删除，请重新选择出现位置')
        if (!(await this.config())) return
        if (this.p.evidence.some((x) => !x.name.trim() || !x.fact.trim() || !x.img))
          return this.toast('请补齐物证名称、原图和关键事实')
        if (this.p.assets.some((x) => x.enabled && !x.done) || (this.review && this.pending.length)) {
          this.close()
          this.go(4)
          return this.toast('请先完成已启用的素材')
        }
        if (!(await this.syncCloud(true))) return
        const p = this.p,
          n = p.nodes[0]
        const cardsrc = (k) => (k?.startsWith('/') || k?.startsWith('https:') ? k : art(k))
        const manifest = {
          version: 'xm.theater.2',
          scene_image: cardsrc(n.img),
          focus_x: 50,
          initial_stage: { choices: n.choices.map((x) => x.label) },
          assets: p.assets.filter((x) => x.enabled && x.done).map((x) => ({ ...x, img: cardsrc(x.img) })),
          plan: toPlan(p),
          evidence: p.evidence,
        }
        const payload = {
          title: p.title,
          summary: p.outline,
          cover_url: cardsrc(p.cover),
          card_mode: 'native_theater',
          card_genre: p.genre,
          first_message: [n.text, n.line].join('\n'),
          system_prompt: p.outline + '\n' + p.cast.map((c) => c.name + ' ' + c.bio).join('\n'),
          theater_manifest_json: manifest,
          visibility: this.review ? 'pending_review' : 'draft',
        }
        this.close()
        this.busy = '正在保存剧场卡…'
        try {
          if (p.target) {
            const saved = await mainApi.getCard(p.target)
            if (saved.visibility !== 'draft') throw Error('该卡已提交或公开，请先在工坊撤回再修改')
            await mainApi.patchCard(p.target, payload)
          } else p.target = (await mainApi.createCard(payload)).id
          p.status = this.review ? '待审核' : '私人草稿'
          await this.save()
          if (!(await this.syncCloud(true))) return
          await refreshCards()
          this.open('done')
        } catch (e) {
          this.toast(e.message)
        } finally {
          this.busy = ''
        }
      },
      async writeTree() {
        if (!this.ai) await this.config()
        if (!this.ai) return this.toast('当前账号暂未启用 AI 编剧')
        if (this.p.cast.some((x) => !x.name.trim()) || this.p.cast.length > 2)
          return this.toast('请确认两位主演姓名')
        this.ask('调用 DeepSeek 编写剧本和人物，消耗 API 额度。原稿保留，新剧本另存。', async () => {
          this.busy = '正在编排场景、分支与人物…'
          try {
            if (!(await this.save())) return this.toast('请先导出并备份当前草稿')
            const { title, outline, genre, cast, evidence } = this.p
            const plan = await api('write', {
              idea: {
                title,
                outline,
                genre,
                evidence: evidence.map(({ name, fact }) => ({ name, fact })),
                cast: cast.map(({ name, job, bio, look }) => ({ name, job, bio, look })),
              },
            })
            if (!valid()) return
            const next = cardFrom({ plan }, false)
            next.evidence = clone(evidence).map((x) => ({ ...x, node: '' }))
            for (const c of next.cast) {
              const prev = cast.find((x) => x.name === c.name)
              if (prev && prev.img && prev.img !== 'sky') {
                c.img = prev.img
                Object.assign(
                  next.assets.find((a) => a.key === c.id),
                  { img: c.img, done: true },
                )
              }
            }
            this.load(next)
            this.selected = next.nodes[0].id
          } catch (e) {
            this.toast(e.message)
          } finally {
            this.busy = ''
          }
        })
      },
      async propose() {
        const m = this.modal
        if (this.thinking) return
        this.thinking = true
        try {
          const t = await api('edit', {
            任务: titles[m],
            大纲: this.p.outline,
            原文: m === 'bio' ? this.actor.bio : m === 'rewrite' ? this.node.text : this.p.outline,
            风格: this.flavor,
            要求: this.instruction,
          })
          if (this.modal === m) this.proposal = t.text
        } catch (e) {
          this.toast(e.message)
        } finally {
          this.thinking = false
        }
      },
      prepare() {
        this.onlyPending = false
        this.filter = '全部'
      },
      bindImg(a, img) {
        Object.assign(a, { img, done: true, review: '待审核' })
        if (a.key === 'cover') this.p.cover = img
        for (const n of this.p.nodes) if (n.slot === a.key) n.img = img
        if (['a', 'b'].includes(a.key)) this.role(a.key).img = img
      },
      async draw(slot, frame, note = '') {
        if (!this.imageReady) throw Error('尚未配置剧场生图服务')
        let ids = []
        if (['a2', 'b2', 'alt'].includes(slot)) ids = [slot[0]]
        if (['a', 'b'].includes(slot) && this.live.find((x) => x.key === slot)) ids = [slot]
        if (slot === 'backdrop' && frame.bg >= 0) ids.push('p' + frame.bg)
        if (slot === 'live' || ['cover', 'peak', 'end1', 'end2'].includes(slot)) {
          const cast = frame ? frame.visible : [0, 1]
          const n = this.p.nodes.find((x) => x.slot === slot)
          const loc = frame ? frame.bg : this.p.places.findIndex((x) => x.name === n?.place)
          const alt = frame ? frame.look === 'alt' : slot === 'end2'
          ids = cast.map((i) => (i === 0 && alt ? 'alt' : 'ab'[i]))
          if (loc >= 0) ids.push('p' + loc)
        }
        const refs = {}
        for (const id of ids) {
          const a = this.live.find((x) => x.key === id)
          if (!a) throw Error('请先生成或启用对应定妆与场景')
          refs[id] = await readRef(a.img)
        }
        if (!valid()) throw Error('当前账号已切换')
        const { img } = await api('image', { slot, plan: toPlan(this.p), frame, refs, note })
        const image = new Image()
        image.src = art(img)
        await image.decode()
        return img
      },
      async makeArt() {
        if (!this.imageReady) await this.config()
        if (!this.imageReady) return this.toast('生图未启用，可逐张上传原画')
        const list = this.p.assets.filter((a) => a.enabled && !a.done && !a.manual)
        this.ask(
          '将依次绘制 ' + list.length + ' 张素材，消耗 Grok API 额度。已完成的画面会保留。',
          async () => {
            const id = ++spin
            this.making = true
            try {
              for (const a of list) {
                if (!valid() || id !== spin || !this.making) break
                this.phase = '正在绘制 ' + a.name
                const img = await this.draw(a.key)
                if (valid() && id === spin) {
                  this.bindImg(a, img)
                  await this.save()
                }
              }
            } catch (e) {
              this.toast(e.message)
            } finally {
              if (id === spin) this.making = false
            }
          },
        )
      },
      regen(a) {
        if (a.manual) return this.toast('自定义素材请使用替换')
        this.ask('将消耗 Grok API 额度重绘这一张。关联素材保留原样。', async () => {
          this.busy = '重绘 ' + a.name
          try {
            const img = await this.draw(a.key, null, a.note)
            if (valid()) {
              this.bindImg(a, img)
              this.inspect(a)
            }
          } catch (e) {
            this.toast(e.message)
          } finally {
            this.busy = ''
          }
        })
      },
      useLine(label) {
        this.utter = label
        this.speak()
      },
      retry() {
        if (this.retryShot) this.speak(this.retryShot)
      },
      async speak(pending) {
        if (this.waiting || !this.utter.trim()) return
        if (!this.imageReady) await this.config()
        if (!this.imageReady) return this.toast('实时试演需要开启剧场生图服务')
        const raw = this.utter.trim(),
          epoch = ++session
        this.retryShot = pending === this.retryShot ? pending : null
        this.waiting = true
        this.phase = '导演正在编排这一幕…'
        const begin = Date.now()
        this.elapsed = 0
        const ticker = setInterval(() => {
          if (epoch === session) this.elapsed = Math.floor((Date.now() - begin) / 1000)
        }, 1000)
        const current = () => valid() && epoch === session
        try {
          const history = this.p.log
            .slice(-24)
            .map(
              (v) =>
                v.t || {
                  user: v.user,
                  place: this.getNode(v.id)?.place,
                  speaker: this.p.cast.findIndex((x) => x.id === v.who),
                  line: v.line,
                  narration: v.narration,
                  anchor: this.p.nodes.findIndex((n) => n.id === v.id),
                },
            )
          const t =
            pending && pending === this.retryShot && pending.user === raw
              ? pending
              : await api('try', {
                  plan: {
                    ...toPlan(this.p),
                    evidence: this.availableClues.map(({ name, fact }) => ({ name, fact })),
                  },
                  history,
                  action: raw,
                })
          if (!current()) return
          this.retryShot = t
          this.phase = '正在按定妆与服装绘制本幕，请稍候…'
          const portraits = []
          if (this.lockedArt) {
            this.phase = '正在绘制现场，保留人物原画…'
            for (const i of t.visible) {
              const key = i === 0 && t.look === 'alt' ? 'alt' : 'ab'[i]
              const asset = this.live.find((x) => x.key === key)
              if (!asset) throw Error('请先准备并启用人物定妆和指定衣装')
              const pic = new Image()
              pic.src = art(asset.img)
              await pic.decode()
              portraits.push({ img: asset.img, name: this.p.cast[i].name })
            }
          }
          if (!current()) return
          const img = await this.draw(this.lockedArt ? 'backdrop' : 'live', t)
          if (!current()) return
          this.p.log.push({ ...rowOf(this.p, t, this.frame), img, portraits })
          this.retryShot = null
          this.utter = ''
        } catch (e) {
          if (current()) this.toast(e.message)
        } finally {
          clearInterval(ticker)
          if (current()) this.waiting = false
        }
      },
    },
  }
  return options
}
