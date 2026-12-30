<template>
  <div class="root" @keydown.esc="escape">
    <header v-if="!wide">
      <div class="bar row">
        <a class="brand" href="#/theater"><img src="/studio-art/star.svg" alt="" />星梦</a
        ><span class="lineV"></span><a class="work" href="#/studio">创作工坊</a
        ><Ico n="right" class="dim crumb" s="14"></Ico
        ><button class="pname" @click="library">
          <span>{{ p.title || '未命名剧场卡' }}</span
          ><Ico n="down" s="15"></Ico>
        </button>
        <div class="grow"></div>
        <button class="sub mode" @click="open('help')"><Ico n="help" s="16"></Ico>使用说明</button>
        <button class="soft" @click="syncCloud()" :disabled="syncing || waiting">
          <Ico n="cloud" s="17"></Ico>{{ syncing ? '保存中' : '保存云草稿' }}
        </button>
        <span class="saved">{{ saved }}</span
        ><button class="ico" title="作品管理" aria-label="作品管理" @click="library">
          <Ico n="menu" s="20"></Ico>
        </button>
      </div>
    </header>
    <div v-if="!wide" class="stepwrap">
      <nav class="row steps" aria-label="制卡进度">
        <template v-for="(name, i) in names">
          <span v-if="i" class="connector" :class="{ lit: p.step > i }"></span>
          <button
            @click="go(i + 1)"
            :class="{ active: p.step === i + 1, passed: p.step > i + 1 }"
            :aria-current="p.step === i + 1 ? 'step' : null"
          >
            <b
              ><Ico v-if="p.step > i + 1" n="check" s="15"></Ico><template v-else>0{{ i + 1 }}</template></b
            >{{ name }}
          </button></template
        >
      </nav>
    </div>
    <main :key="p.step" :class="{ full: wide }">
      <section v-if="p.step === 1" class="start">
        <div class="cover" :style="bg(p.cover, p.cover === 'summer' ? '62% center' : 'center 24%')">
          <div class="coverbar row">
            <span class="posterchip"><Ico n="film" s="16"></Ico>互动剧场</span>
            <div class="grow"></div>
            <button class="glass" @click="pick('cover')"><Ico n="image" s="16"></Ico>更换封面</button
            ><button class="ico glass" title="查看原图" @click="big(p.cover)"><Ico n="expand"></Ico></button>
          </div>
          <div class="postertext">
            <div class="posterline"><span></span>✦<span></span></div>
            <h1 :class="{ long: p.title.length > 8 }">{{ p.title || '故事未命名' }}</h1>
            <div class="posterMeta">
              <span>{{ p.genre }}</span
              ><i></i><span>互动视觉小说</span>
            </div>
          </div>
        </div>
        <div class="idea">
          <div class="row">
            <h1>故事构思</h1>
            <div class="grow"></div>
            <button class="soft" @click="open('ideas')"><Ico n="spark" s="16"></Ico>灵感示例</button>
          </div>
          <p class="lead">
            {{ ai ? 'DeepSeek V4.1 Flash 编剧' : '手动编辑模式' }}　·　{{
              imageReady ? 'Grok Imagine 2.0 美术' : '可上传原画'
            }}
          </p>
          <div class="two names">
            <label
              >作品名称<input v-model.trim="p.title" placeholder="给故事取个名字" maxlength="24"
            /></label>
            <label
              >故事题材<select v-model="p.genre">
                <option v-for="g in genres">{{ g }}</option>
              </select></label
            >
          </div>
          <div class="row label">
            创意与大纲 <button class="textbtn" @click="open('clues')">物证 · {{ p.evidence.length }}</button
            ><span class="grow"></span
            ><button class="textbtn" @click="open('inspire')"><Ico n="wand" s="16"></Ico>帮我润色</button>
          </div>
          <div class="paper">
            <textarea
              v-model="p.outline"
              spellcheck="false"
              placeholder="可以写下一个场景、想传达的情绪，或已经想好的结局…"
              maxlength="4000"
            ></textarea>
            <div class="row">
              <span>支持粘贴已有剧本</span><span class="grow"></span>{{ p.outline.length }} / 4000
            </div>
          </div>
          <div class="row label">出场人物 <small>选填，支持两位主演</small></div>
          <div class="castrow row">
            <button v-for="x in p.cast" class="pill" @click="quickRole(x)">
              <span :style="bg(x.img, x.img === 'summer' ? '64% 30%' : 'center 21%')"></span
              >{{ x.name }}</button
            ><button v-if="p.cast.length < 2" class="dash" @click="quickRole()" title="添加人物">
              <Ico n="plus"></Ico>添加
            </button>
          </div>
          <div class="bottom row">
            <button class="sub" @click="library"><Ico n="folder"></Ico>我的草稿</button>
            <div class="grow"></div>
            <button class="soft" @click="start(-1)">新建空白</button
            ><button class="cta" @click="compose()">
              <Ico n="spark" s="19"></Ico>{{ p.nodes.length ? '进入剧情树' : 'AI 编写剧本'
              }}<Ico n="arrow" s="19"></Ico>
            </button>
          </div>
        </div>
      </section>
      <section v-if="p.step === 2 && node">
        <div class="row heading">
          <h1>剧情树</h1>
          <span class="sub">{{ p.nodes.length }} 个节点 · {{ endings }} 个结局</span>
          <div class="grow"></div>
          <button class="soft" @click="compose(true)"><Ico n="refresh" s="16"></Ico>重写剧本</button
          ><button class="cta" @click="confirmTree">确认剧本<Ico n="arrow"></Ico></button>
        </div>
        <div class="split treeLayout">
          <div class="canvas box" ref="plane">
            <div class="row tools">
              <div class="tabs">
                <button :class="{ on: !list }" @click="list = false">
                  <Ico n="branch" s="16"></Ico>剧情树</button
                ><button :class="{ on: list }" @click="list = true"><Ico n="doc" s="16"></Ico>剧本</button>
              </div>
              <div class="grow"></div>
              <button class="ico" title="撤销上次编辑" :disabled="!past.length" @click="undo">
                <Ico n="undo"></Ico>
              </button>
              <template v-if="!list"
                ><button @click="zoom = Math.max(0.45, zoom - 0.1)" class="ico" title="缩小">
                  <Ico n="minus" s="16"></Ico>
                </button>
                <button class="percent" @click="fit()" title="适应画布">{{ Math.round(zoom * 100) }}%</button
                ><button class="ico" @click="zoom = Math.min(1.5, zoom + 0.1)" title="放大">
                  <Ico n="plus" s="16"></Ico></button
                ><button class="ico" title="适应画布" @click="fit"><Ico n="expand" s="16"></Ico></button
              ></template>
            </div>
            <div
              class="plot"
              ref="plot"
              v-if="!list"
              @pointerdown="pan($event)"
              @pointermove="move($event)"
              @pointerup="drag = null"
              @pointercancel="drag = null"
            >
              <div
                :style="{
                  width: graph.width * zoom + 'px',
                  height: graph.height * zoom + 'px',
                  margin: 'auto',
                  flexShrink: 0,
                }"
              >
                <div
                  class="sheet"
                  :style="{
                    width: graph.width + 'px',
                    height: graph.height + 'px',
                    transform: 'scale(' + zoom + ')',
                  }"
                >
                  <svg class="wires" width="100%" height="100%">
                    <path
                      v-for="l in graph.edges"
                      :d="l.d"
                      :class="{ hi: l.from === node.id || l.to === node.id }"
                    />
                  </svg>
                  <button
                    v-for="(item, i) in p.nodes"
                    class="node"
                    :class="{ active: item === node }"
                    :style="{ left: graph.pos[item.id].x + 'px', top: graph.pos[item.id].y + 'px' }"
                    @click="selected = item.id"
                  >
                    <span class="shot" :style="bg(item.img)"
                      ><em :class="{ gold: !item.choices.length }">{{ kind(item) }}</em
                      ><Ico v-if="item.locked" n="lock" s="14"></Ico></span
                    ><strong>{{ item.title || '未命名' }}</strong
                    ><small>{{ role(item.who)?.name || '旁白' }}　·　{{ item.place }}</small>
                  </button>
                </div>
              </div>
            </div>
            <div v-else class="script">
              <button
                v-for="(item, i) in p.nodes"
                @click="selected = item.id"
                :class="{ chosen: item === node }"
              >
                <b>{{ num(i + 1) }}　{{ item.title }}</b>
                <p>{{ item.text }}</p>
                <div class="tint">{{ role(item.who)?.name || '旁白' }}　“{{ item.line }}”</div>
                <small>{{ item.choices.map((q) => '→ ' + q.label).join('　') || '故事结束' }}</small>
              </button>
            </div>
            <div class="row mapfoot">
              <span class="sub">{{ list ? '选择段落，在右侧编辑' : '拖动画布 · 选中节点即可编辑' }}</span>
              <div class="grow"></div>
              <button class="textbtn" @click="newBranch"><Ico n="plus" s="16"></Ico>添加分支</button>
            </div>
          </div>
          <aside class="box editor" :key="node.id">
            <div class="row bar2">
              <b>编辑节点</b><span class="grow"></span
              ><button
                class="ico"
                :class="{ tint: node.locked }"
                @click="node.locked = !node.locked"
                :title="node.locked ? '解除锁定' : '锁定以保留该节点'"
              >
                <Ico n="lock" s="16"></Ico></button
              ><button
                class="ico"
                :disabled="node.locked || node === p.nodes[0]"
                title="删除节点"
                @click="askDelete('node')"
              >
                <Ico n="trash" s="16"></Ico>
              </button>
            </div>
            <fieldset :disabled="node.locked" @focusin="remember($event)">
              <div class="row sceneName">
                <button class="newimg" title="更换节点画面" @click="pick('node')" :style="bg(node.img)">
                  <Ico n="image"></Ico>
                </button>
                <div class="grow">
                  <input aria-label="节点标题" v-model="node.title" maxlength="24" /><input
                    aria-label="场景地点"
                    v-model="node.place"
                    maxlength="32"
                  />
                </div>
              </div>
              <div class="row label">
                场景描述
                <div class="grow"></div>
                <button class="textbtn" @click="open('rewrite')"><Ico n="spark" s="15"></Ico>AI 改写</button>
              </div>
              <textarea aria-label="场景描述" rows="3" v-model="node.text"></textarea>
              <div class="row label">
                出场台词<select aria-label="出场人物" class="mini" v-model="node.who">
                  <option value="">旁白</option>
                  <option v-for="x in p.cast" :value="x.id">{{ x.name }}</option>
                </select>
              </div>
              <textarea aria-label="出场台词" rows="2" v-model="node.line"></textarea>
              <div class="row label">
                互动选项<button class="textbtn" @click="newBranch"><Ico n="plus" s="15"></Ico>新增</button>
              </div>
              <div v-for="(q, i) in node.choices" class="row choiceEdit">
                <input v-model="q.label" aria-label="选项文案" /><select
                  :value="q.to"
                  @change="relink(q, $event)"
                  aria-label="去往"
                >
                  <option v-for="k in destinations" :value="k.id">{{ k.title }}</option></select
                ><button class="ico" @click="unlink(i)" title="移除选项"><Ico n="close" s="15"></Ico></button>
              </div>
              <small v-if="!node.choices.length">到此结束。添加选项可以继续故事。</small>
              <div class="row extras">
                <label class="checkbox"><input type="checkbox" v-model="node.cg" />关键 CG</label
                ><span class="grow"></span
                ><button class="textbtn" @click="visual(node)"><Ico n="film" s="15"></Ico>演出设置</button>
              </div>
            </fieldset>
            <button class="soft stretch" @click="play(node.id)"><Ico n="play" s="15"></Ico>从这里试演</button>
          </aside>
        </div>
      </section>
      <section v-if="p.step === 3">
        <div class="row heading">
          <h1>角色设定</h1>
          <span class="sub">共 {{ p.cast.length }} 人</span>
          <div class="grow"></div>
          <button class="soft" @click="go(2)">返回剧本</button
          ><button class="cta" @click="go(4)">准备演出素材<Ico n="arrow"></Ico></button>
        </div>
        <div class="split castLayout">
          <aside class="box roster">
            <button v-for="x in p.cast" @click="focusRole = x.id" :class="{ sel: x === actor }">
              <span :style="bg(x.img, x.img === 'summer' ? '65% center' : 'center 24%')"></span>
              <div>
                <b>{{ x.name }}</b
                ><small>{{ x.job || '待设定' }}</small>
              </div>
            </button>
            <button v-if="p.cast.length < 2" class="dash" @click="quickRole()">
              <Ico n="plus"></Ico>添加人物
            </button>
          </aside>
          <template v-if="actor">
            <div
              class="portrait"
              :style="bg(actor.img, actor.img === 'summer' ? '65% center' : 'center 28%')"
            >
              <button class="glass" @click="pick('actor')"><Ico n="upload" s="16"></Ico>更换原画</button>
              <div>
                <h1>{{ actor.name }}</h1>
                <p>{{ actor.job }}</p>
                <span>出场 {{ appears.length }} 个节点</span>
              </div>
            </div>
            <div class="box charfields" :key="actor.id">
              <div class="row bar2">
                <b>人物档案</b><span class="grow"></span
                ><button class="textbtn" @click="open('bio')"><Ico n="spark" s="16"></Ico>AI 补全</button
                ><button class="ico" title="移除人物" @click="askDelete('role')">
                  <Ico n="trash" s="16"></Ico>
                </button>
              </div>
              <div class="two">
                <label>姓名<input v-model="actor.name" maxlength="16" placeholder="角色名" /></label
                ><label>身份<input v-model="actor.job" placeholder="年龄与职业" /></label>
              </div>
              <label>性格与背景<textarea v-model="actor.bio" rows="2"></textarea></label>
              <label>此刻最想做的事<input v-model="actor.wish" /></label>
              <label
                >保持一致的视觉特征<input v-model="actor.look" placeholder="例如发色、瞳色、标志性配饰"
              /></label>
              <details>
                <summary>服装与动作</summary>
                <label>常服<textarea v-model="actor.clothes"></textarea></label
                ><label>备用服装<textarea v-model="actor.alt"></textarea></label
                ><label>表情动作<textarea v-model="actor.expression"></textarea></label>
              </details>
              <details>
                <summary>
                  <Ico n="lock" s="16"></Ico>人物秘密与知情范围<small>{{
                    actor.know.length ? '另有 ' + actor.know.length + ' 人知情' : '仅本人知道'
                  }}</small>
                </summary>
                <textarea
                  v-model="actor.secret"
                  rows="2"
                  aria-label="秘密"
                  placeholder="写一个不希望其他人知道的细节"
                ></textarea>
                <div class="row wrap">
                  <label v-for="x in p.cast.filter((x) => x !== actor)" class="checkbox"
                    ><input type="checkbox" v-model="actor.know" :value="x.id" />{{ x.name }}也知情</label
                  >
                </div>
                <label
                  >关系补充<input v-model="actor.relationship" placeholder="和其他人有什么约定、误会或牵挂？"
                /></label>
              </details>
              <div class="label">出场节点</div>
              <div class="row wrap">
                <button class="tag" v-for="n in appears" @click="editNode(n.id)">
                  {{ n.title }}<Ico n="right" s="13"></Ico></button
                ><button @click="open('appear')" class="tag"><Ico n="plus" s="14"></Ico>分配出场</button>
              </div>
            </div></template
          >
        </div>
      </section>
      <section v-if="p.step === 4" class="assets">
        <div class="row heading">
          <h1>演出素材</h1>
          <span class="sub">{{ done }} / {{ p.assets.length }} 份已就绪</span><span class="grow"></span>
          <button v-if="!making && p.assets.some((a) => a.enabled && !a.done)" class="cta" @click="makeArt">
            <Ico n="spark"></Ico>{{ done ? '继续生成' : '生成全部素材' }}</button
          ><button v-if="making" class="soft" @click="making = false">完成本张后暂停</button>
          <button :class="done === p.assets.length ? 'cta' : 'soft'" @click="go(5)">
            <Ico n="play" s="16"></Ico>进入试演
          </button>
        </div>
        <div class="wideBanner row" :style="bg(p.cover, 'center 36%')">
          <div>
            <div class="eyeline">✦　{{ p.title }}</div>
            <h2>
              {{
                making
                  ? phase
                  : done === p.assets.length
                    ? '素材已就绪，看看演出效果'
                    : '已按剧本整理素材清单'
              }}
            </h2>
            <p>
              {{ p.cast.length }} 位角色　·　{{ tally('立绘') }} 张立绘　·　{{ tally('场景') }} 处场景　·　{{
                tally('关键 CG') + tally('结局 CG')
              }}
              张 CG
            </p>
            <div class="meter"><div :style="{ width: (100 * done) / p.assets.length + '%' }"></div></div>
          </div>
        </div>
        <div class="row filters">
          <div class="tabs">
            <button
              v-for="t in ['全部', '立绘', '场景', '关键 CG', '结局 CG']"
              @click="filter = t"
              :class="{ on: filter === t }"
            >
              {{ t }} <small>{{ t === '全部' ? p.assets.length : tally(t) }}</small>
            </button>
          </div>
          <div class="grow"></div>
          <span class="sub" v-if="!review"><Ico n="check" s="15"></Ico>素材可自行核对</span
          ><button v-if="review" class="soft" @click="batch">批量通过</button
          ><button v-if="review" class="soft" @click="onlyPending = !onlyPending">
            {{ onlyPending ? '查看所有' : '只看待审核' }}</button
          ><button class="soft" @click="open('clues')">物证原件 · {{ p.evidence.length }}</button
          ><button class="soft" @click="visual(p.nodes.find((n) => !n.choices.length))">
            <Ico n="film" s="16"></Ico>过场与视频</button
          ><button class="soft" @click="open('addAsset')"><Ico n="plus"></Ico>添加素材</button>
        </div>
        <p class="sub small">每组两位主演，第二结局使用主角备用装。点击图片可对照原画或单张重绘。</p>
        <template v-for="g in buckets"
          ><h3 class="groupname">
            {{ g.name }}<small>{{ g.items.length }} 份</small>
          </h3>
          <div class="assetgrid" :class="{ tall: g.items[0].type === '立绘' }">
            <button class="asset" v-for="a in g.items" :class="{ off: !a.enabled }" @click="inspect(a)">
              <span class="thumb" :style="tile(a)"
                ><span class="status" v-if="!a.done || review || !a.enabled">{{
                  !a.done ? '待生成' : !a.enabled ? '停用' : a.review
                }}</span
                ><Ico v-else n="check" s="18"></Ico
                ><span class="mask"><Ico n="expand"></Ico>查看对照</span></span
              ><span class="aname">{{ a.name.split(' · ').at(-1) }}<Ico n="menu" s="16"></Ico></span>
            </button></div
        ></template>
        <div class="empty" v-if="!buckets.length">此分类没有素材</div>
      </section>
      <section v-if="p.step === 5 && current" class="play">
        <div class="row heading" v-if="!wide">
          <h1>自由试演</h1>
          <button class="tag" @click="open('jump')">{{ current.title }}<Ico n="down" s="14"></Ico></button
          ><span class="grow"></span>
          <button class="soft" @click="editNode(current.id)"><Ico n="edit" s="16"></Ico>编辑本幕</button
          ><button class="cta" @click="open('publish')">
            {{ review ? '提交审核' : '完成制卡' }}<Ico n="arrow"></Ico>
          </button>
        </div>
        <div class="row noticebar" v-if="!wide">
          <select v-model="lockedArt" :disabled="waiting" aria-label="试演画面">
            <option :value="true">锁定原画 · 实时场景</option>
            <option :value="false">整幅 CG · 细节可能变化</option></select
          ><button class="tag" @click="open('clues')">物证原件 · {{ availableClues.length }}</button
          ><span class="sub">{{
            waiting ? '上一幕已保留' : frame.user || '按已编排的选项推进，或输入新行动'
          }}</span
          ><span class="grow"></span
          ><button v-if="retryShot && !waiting" class="soft" @click="retry">重试画面</button>
        </div>
        <div class="stage" :class="{ expanded: wide }" :style="bg(stageImg, 'center 40%')">
          <div class="cut" v-if="cut" :style="bg(current.cut)">
            <span>{{ current.title }}</span
            ><button class="glass" @click="cut = false">进入下一幕 <Ico n="arrow"></Ico></button>
          </div>
          <div class="stagebar row">
            <button class="glass" @click="open('jump')">
              <Ico n="branch" s="16"></Ico>{{ frame.t?.place || current.place }}</button
            ><button class="glass" v-if="availableClues.length" @click="open('clues')">查看原件</button>
            <div class="grow"></div>
            <button class="glass" @click="open('history')"><Ico n="clock" s="16"></Ico>回溯</button
            ><button class="ico glass" title="重新试演" @click="restart"><Ico n="refresh"></Ico></button
            ><button class="ico glass" title="沉浸模式" @click="wide = !wide">
              <Ico :n="wide ? 'close' : 'expand'"></Ico>
            </button>
          </div>
          <div v-if="frame.portraits?.length" class="pinned">
            <img v-for="actor in frame.portraits" :key="actor.name" :src="art(actor.img)" :alt="actor.name" />
          </div>
          <div
            v-if="sprite"
            class="sprite"
            :class="{ solid: sprite.tile < 0 }"
            :key="stageImg + sprite.img + sprite.tile"
            :style="tile(sprite)"
          ></div>
          <div class="vn">
            <div class="dialogue">
              <p>{{ frame.narration }}</p>
              <div class="lineTitle">
                <b>{{ role(frame.who)?.name || '旁白' }}</b
                ><span></span>
              </div>
              <div class="speech" aria-live="polite">
                {{ waiting ? phase + '　' + elapsed + ' 秒' : frame.line }}
              </div>
            </div>
            <div class="responses" v-if="!waiting">
              <template v-if="frame.t"
                ><button v-for="(c, j) in frame.t.choices" @click="useLine(c)">
                  <small>{{ num(j + 1) }}</small
                  >{{ c }}</button
                ><button v-if="frame.off" @click="capture">收录为新分支</button
                ><button v-else @click="play(current.id)">查看原节点 · {{ current.title }}</button></template
              ><template v-else-if="frame.off"
                ><button @click="capture"><Ico n="branch" s="16"></Ico>收录为新分支</button
                ><button @click="backToStory"><Ico n="undo" s="15"></Ico>回到原剧情</button></template
              >
              <template v-else
                ><button v-for="(c, j) in current.choices" @click="choose(c)">
                  <small>{{ num(j + 1) }}</small
                  >{{ c.label }}<Ico n="right" s="15"></Ico>
                </button>
                <button
                  v-if="!current.choices.length && current.clip"
                  @click="visualId = current.id; movie()"
                >
                  <Ico n="play" s="15"></Ico>播放结局短片
                </button>
                <button v-if="!current.choices.length" @click="restart">
                  结局 · 重新试演<Ico n="refresh"></Ico></button
              ></template>
            </div>
          </div>
        </div>
        <form class="row composer" @submit.prevent="speak">
          <button type="button" class="tag" :disabled="cut" @click="open('props')">
            <Ico n="layers" s="17"></Ico>道具
          </button>
          <input
            v-model="utter"
            :disabled="waiting || cut"
            placeholder="输入台词或行动，实时演出下一幕…"
            maxlength="350"
            aria-label="自由试演输入"
          /><button class="cta" :disabled="cut || waiting || !utter.trim()" title="发送">
            <Ico n="send" s="18"></Ico>
          </button>
        </form>
        <p class="footnote">
          原剧本选项沿用素材。自由试演会调用文字与图片服务，产生 API 费用，画面就绪后推进剧情。
        </p>
      </section>
    </main>
    <dialog
      ref="modal"
      @cancel.prevent="close"
      @click.self="close"
      :class="{
        roomy: ['pick', 'inspect', 'history', 'ideas', 'jump'].includes(modal),
        widepic: modal === 'big',
      }"
    >
      <div class="modalwrap" v-if="modal">
        <div class="row modhead">
          <h2>{{ titles[modal] }}</h2>
          <span class="grow"></span
          ><button title="关闭" class="ico" @click="close"><Ico n="close" s="20"></Ico></button>
        </div>
        <div class="body">
          <template v-if="modal === 'visual' && visualNode">
            <label
              >选择节点<select v-model="visualId">
                <option v-for="n in p.nodes" :value="n.id">{{ n.title }} · {{ kind(n) }}</option>
              </select></label
            >
            <label v-if="visualNode.who"
              >出场立绘<select v-model="visualNode.mood" :disabled="visualNode.locked">
                <option :value="undefined">自动</option>
                <option v-for="(m, i) in moods.slice(0, visualNode.who === p.cast[0]?.id ? 3 : 2)" :value="i">
                  {{ m }}
                </option>
              </select></label
            >
            <small>显示场景时使用选定立绘，整幅 CG 会隐藏立绘。</small>
            <label>入场过渡图</label>
            <div class="row">
              <button class="dash" @click="pick('cut')" :disabled="visualNode.locked">
                <Ico n="image"></Ico>{{ visualNode.cut ? '更换过场图' : '添加过场图' }}
              </button>
              <template v-if="visualNode.cut"
                ><span class="newimg" :style="bg(visualNode.cut)"></span
                ><button class="textbtn" @click="visualNode.cut = ''" :disabled="visualNode.locked">
                  移除
                </button></template
              >
            </div>
            <template v-if="!visualNode.choices.length"
              ><label>结局短片 · 本机播放</label>
              <div class="row wrap">
                <button class="soft" :disabled="visualNode.locked" @click="$refs.video.click()">
                  <Ico n="film"></Ico>{{ visualNode.clip ? '换视频' : '选择视频' }}
                </button>
                <button v-if="visualNode.clip" class="textbtn" @click="movie">预览</button
                ><button
                  v-if="visualNode.clip"
                  class="textbtn"
                  @click="visualNode.clip = null"
                  :disabled="visualNode.locked"
                >
                  移除
                </button>
              </div>
              <small>{{ visualNode.clip?.name || 'MP4 或 WebM，最大 80 MB。导出只保留文件名。' }}</small>
            </template>
            <button class="cta stretch end" @click="close">完成</button></template
          >
          <video
            v-if="modal === 'movie' && videoSrc"
            :src="videoSrc"
            controls
            playsinline
            class="big"
            @error="toast('本机无法播放该编码，请更换视频')"
          ></video>
          <template v-if="modal === 'help'"
            ><p>
              从大纲开始，编剧会为两位主演和三处地点生成可编辑的剧本。确认剧情后可上传定妆、逐张绘制或生成一整套素材。AI
              服务消耗供应商额度。
            </p>
            <p>重要线索请存为物证原件，填写编号和关键特征。演出插图只表现情境，查证请放大原件。</p>
            <p>本机自动保存。云草稿需手动保存，结局视频仅保存在本机。完成制卡默认保存私人剧场卡。</p>
            <a href="#/ai-studio/legacy" class="textbtn">访问旧版向导与草稿 →</a></template
          >
          <template v-if="modal === 'clues'">
            <p v-if="!availableClues.length && p.step === 5">本路线尚未发现物证。</p>
            <p>编号、文字和细小痕迹以原件为准。点击图片放大查看。</p>
            <div v-for="(e, i) in availableClues" class="clue" :key="e.id">
              <button
                class="picture"
                :style="bg(e.img)"
                @click="e.img ? big(e.img) : pick(e)"
                :disabled="p.step === 5 && !e.img"
              >
                {{ e.img ? '' : '上传原件' }}
              </button>
              <div v-if="p.step !== 5">
                <input v-model="e.name" maxlength="42" placeholder="物证编号与名称" /><textarea
                  rows="3"
                  maxlength="500"
                  v-model="e.fact"
                  placeholder="不可改变的事实，如窑痕形状、编号与时间"
                ></textarea>
                <select v-model="e.node" aria-label="物证首次出现">
                  <option value="">从开场可见</option>
                  <option v-for="n in p.nodes" :value="n.id">{{ n.title }} 起可见</option>
                </select>
                <button class="textbtn" @click="pick(e)">替换原图</button>　<button
                  class="textbtn"
                  @click="p.evidence.splice(i, 1)"
                >
                  移除
                </button>
              </div>
              <div v-else>
                <b>{{ e.name }}</b>
                <p>{{ e.fact }}</p>
              </div>
            </div>
            <button class="soft" v-if="p.step !== 5" @click="addClue">＋ 添加物证</button
            ><button class="cta stretch end" @click="close">完成</button></template
          >
          <template v-if="modal === 'library'"
            ><div class="row">
              <button class="cta" @click="start(-1)"><Ico n="plus"></Ico>新建作品</button
              ><button class="soft" @click="download"><Ico n="download"></Ico>导出当前卡</button>
            </div>
            <h3>云端草稿</h3>
            <button class="entry" v-for="it in cloud" @click="loadRemote(it)">
              <span :style="bg(it.cover)"></span>
              <div>{{ it.title || '未命名' }} · {{ names[it.step - 1] }}</div></button
            ><small v-if="!cloud.length">暂无云端草稿</small>
            <h3>这台设备</h3>
            <button class="entry" v-for="it in libraryItems" @click="load(it)">
              <span :style="bg(it.cover)"></span>
              <div class="grow">
                <b>{{ it.title || '未命名' }}</b
                ><small>{{ it.genre }} · {{ it.status }} · {{ it.note || names[it.step - 1] }}</small>
              </div>
              <small>{{ it.id === p.id ? '正在编辑' : '打开' }}</small>
            </button>
            <a class="textbtn" href="#/ai-studio/legacy">访问旧版草稿 →</a></template
          >
          <template v-if="modal === 'ideas'"
            ><p>以完整剧本为起点。载入一份新的副本，原来的草稿会保留。</p>
            <div class="gallery">
              <button v-for="s in catalog" @click="sample(s)">
                <span :style="bg('live-' + s.id + '-cover')"></span><b>{{ s.plan.idea.title }}</b
                ><small>{{ s.plan.idea.genre }}</small>
              </button>
            </div></template
          >
          <template v-if="modal === 'pick'">
            <button @click="$refs.upload.click()" class="dash stretch">
              <Ico n="upload"></Ico>上传本地图片 · JPG、PNG 或 WebP
            </button>
            <h3>示例图库</h3>
            <div class="gallery picks">
              <button v-for="k in covers" @click="setImage(k)" :title="'使用示例 ' + k">
                <span :style="bg(k)"></span>
              </button></div
          ></template>
          <img v-if="modal === 'big'" :src="art(preview)" alt="封面大图" class="big" />
          <template v-if="modal === 'quick'"
            ><div class="row">
              <button class="refpic" :style="bg(draft.img)" @click="pick('quick')">
                <Ico n="image"></Ico>
              </button>
              <div class="grow">
                <label>角色姓名<input v-model.trim="draft.name" maxlength="16" placeholder="名字" /></label
                ><button class="textbtn" @click="pick('quick')">选择或上传原画</button>
              </div>
            </div>
            <label
              >简单人设<textarea
                v-model="draft.bio"
                rows="3"
                placeholder="比如总用玩笑掩饰不舍的插画师"
              ></textarea>
            </label>
            <div class="row end">
              <button
                v-if="role(draft.id)"
                class="sub"
                @click="focusRole = draft.id; askDelete('role')"
              >
                移除
              </button>
              <div class="grow"></div>
              <button class="cta" @click="saveRole">保存角色</button>
            </div>
          </template>
          <template v-if="['inspire', 'rewrite', 'bio'].includes(modal)">
            <p>选择方向，先预览再决定是否采用。</p>
            <div class="row wrap">
              <button class="tag" v-for="z in styles" :class="{ on: z === flavor }" @click="flavor = z">
                {{ z }}
              </button>
            </div>
            <label v-if="modal !== 'bio'"
              >补充想法<input v-model="instruction" placeholder="写入这一段的细节或一句台词"
            /></label>
            <div v-if="proposal" class="proposal">{{ proposal }}</div>
            <div class="row end">
              <button class="soft" @click="propose">
                <Ico n="spark"></Ico>{{ thinking ? '正在编写…' : proposal ? '换一版' : '生成建议' }}</button
              ><button class="cta" :disabled="!proposal" @click="applyProposal">采用修改</button>
            </div>
          </template>
          <template v-if="modal === 'branch'">
            <label>玩家的选项<input v-model="branch.label" maxlength="36" /></label>
            <label
              >剧情去向<select v-model="branch.to">
                <option value="">新建节点</option>
                <option v-for="d in destinations" :value="d.id">{{ d.title }}</option>
              </select></label
            >
            <template v-if="!branch.to"
              ><label>节点名称<input v-model="branch.title" maxlength="24" /></label
              ><label
                >下一幕发生什么<textarea
                  rows="3"
                  v-model="branch.text"
                  placeholder="一句话即可，稍后可以让 AI 改写"
                ></textarea></label
            ></template>
            <button class="cta stretch end" @click="addBranch">确认添加</button></template
          >
          <template v-if="modal === 'appear'"
            ><p>把本幕的出场台词交给 {{ actor.name }}。</p>
            <button
              class="entry"
              v-for="n in p.nodes"
              :disabled="n.locked"
              @click="n.who = actor.id; close()"
            >
              <span :style="bg(n.img)"></span><b>{{ n.title }}</b>
              <div class="grow"></div>
              <small>{{ role(n.who)?.name || '旁白' }}</small>
            </button></template
          >
          <template v-if="modal === 'confirm'"
            ><p>{{ question }}</p>
            <div class="row end">
              <button class="soft" @click="close">取消</button
              ><button class="cta" @click="answer">确认</button>
            </div></template
          >
          <template v-if="modal === 'inspect' && asset">
            <div class="compare">
              <div>
                <span class="picture" :style="bg(original(asset), 'center 28%')"></span
                ><small>参考原图</small>
              </div>
              <div>
                <span class="picture" :style="tile(asset)"></span
                ><small>{{ asset.name }} · {{ asset.done ? '已就绪' : '效果预览' }}</small>
              </div>
            </div>
            <div class="row wrap end">
              <button class="soft" @click="regen(asset)">
                <Ico n="refresh"></Ico>{{ asset.done ? '换一版' : '生成这张' }}</button
              ><button class="soft" @click="pick('asset')"><Ico n="upload" s="16"></Ico>替换</button
              ><button class="soft" @click="asset.enabled = !asset.enabled">
                {{ asset.enabled ? '停用素材' : '启用素材' }}</button
              ><span class="grow"></span
              ><button class="soft" @click="nextArt">下一张<Ico n="right"></Ico></button>
            </div>
            <div v-if="asset.done && asset.enabled" class="end">
              <label>审核意见<input v-model="asset.note" placeholder="退回时注明需要修正的细节" /></label>
              <div class="row end">
                <b>{{ asset.review }}</b>
                <div class="grow"></div>
                <button class="soft" @click="comment(false)">退回重做</button
                ><button class="cta" @click="comment(true)">审核通过</button>
              </div>
            </div>
          </template>
          <template v-if="modal === 'addAsset'"
            ><label>素材名称<input v-model="extra.name" maxlength="32" /></label
            ><label
              >用途<select v-model="extra.type" @change="extra.ref = ''">
                <option v-for="k in ['场景', '立绘', '关键 CG', '结局 CG']">{{ k }}</option>
              </select></label
            ><label
              >使用位置<select v-model="extra.ref">
                <option disabled value="">请选择</option>
                <option v-for="z in extra.type === '立绘' ? p.cast : p.nodes" :value="z.id">
                  {{ z.title || z.name }}
                </option>
              </select></label
            ><button class="cta stretch end" @click="addAsset">选择图片</button></template
          >
          <template v-if="modal === 'jump'"
            ><p>选择试演起点。剧本内容保持不变。</p>
            <div class="gallery">
              <button v-for="n in p.nodes" @click="play(n.id)">
                <span :style="bg(n.img)"></span><b>{{ n.title }}</b
                ><small>{{ kind(n) }}</small>
              </button>
            </div></template
          >
          <template v-if="modal === 'history'"
            ><p>点击任意一次决定，回到当时的场景。之后的试演记录会从当前路线移除。</p>
            <button class="entry" v-for="(v, i) in p.log" @click="rewind(i)">
              <b>{{ num(i + 1) }}</b>
              <div class="grow">
                <b>{{ v.user || getNode(v.id)?.title }}</b
                ><small>{{ v.line }}</small>
              </div>
              <Ico n="undo"></Ico></button
          ></template>
          <template v-if="modal === 'props'"
            ><p>选择要给对方看的道具，或写下一个新的道具。</p>
            <div class="row wrap">
              <button class="tag" v-for="q in ['手电筒', '钢笔', '空白纸条']" @click="prop = q">
                {{ q }}
              </button>
            </div>
            <label>道具名称<input maxlength="30" v-model="prop" /></label
            ><button class="cta stretch end" @click="useProp">出示道具</button></template
          >
          <template v-if="modal === 'publish'"
            ><div class="miniPoster" :style="bg(p.cover)">{{ p.title }}</div>
            <p>
              {{ p.cast.length }} 位角色 · {{ p.nodes.length }} 个节点 ·
              {{ p.assets.filter((a) => a.done && a.enabled).length }} 份可用素材
            </p>
            <p v-if="review">
              审核已开启。{{
                pending.length ? '请处理 ' + pending.length + ' 份未通过的素材。' : '确认后进入平台审核。'
              }}
            </p>
            <p v-else>审核未开启。保存一份可继续编辑的私人作品，不会发布到线上剧场。</p>
            <p v-if="p.assets.length !== done">请完成已启用的素材，或先停用不需要的画面。</p>
            <button class="cta stretch" @click="finish">
              {{ review ? (pending.length ? '前往审核素材' : '提交作品审核') : '保存到我的作品' }}
            </button></template
          >
          <template v-if="modal === 'done'"
            ><div class="success"><Ico n="check" s="36"></Ico></div>
            <h2 class="center">{{ p.status }}</h2>
            <p class="center">《{{ p.title }}》已保存到星梦创作工坊，可在我的作品中继续编辑。</p>
            <div class="row end">
              <button @click="library" class="soft">我的作品</button
              ><button class="cta" @click="download"><Ico n="download"></Ico>导出剧场卡</button>
            </div></template
          >
        </div>
        <div class="toast" v-if="notice" role="status">{{ notice }}</div>
      </div>
    </dialog>
    <input hidden type="file" ref="video" accept="video/mp4,video/webm" @change="uploadClip" />
    <input hidden type="file" ref="upload" accept="image/png,image/webp,image/jpeg" @change="upload" />
    <div class="curtain" v-if="busy" role="status">
      <div class="loader"><Ico n="spark" s="34"></Ico></div>
      <h2>{{ busy }}</h2>
      <p>模型服务调用中，请保留当前页面</p>
    </div>
    <transition
      ><div class="toast" v-if="notice && !modal" role="status">{{ notice }}</div></transition
    >
  </div>
</template>
