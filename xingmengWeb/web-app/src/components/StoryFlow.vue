<script setup lang="ts">
import {computed} from 'vue'
import {API_BASE} from '../api/client'
import {groupScenes,type Snapshot} from '../storyInline'
const props=defineProps<{text:string; record:Snapshot; live?:boolean}>()
const emit=defineEmits<{preview:[url:string,caption:string];fill:[text:string]}>()
const scenes=computed(()=>groupScenes(props.text,props.record.marks))
const rows=computed(()=>Object.entries(props.record.state||{}))
const source=(url:string)=>/^\/(api|uploads)\//.test(url)?API_BASE+url:url
const tint=(s:string)=>Array.from(s).reduce((n,c)=>n+c.charCodeAt(0)*29,0)%360
</script>
<template>
  <div class="story-run">
    <template v-for="scene in scenes" :key="scene.id">
      <div v-if="scene.kind==='text'" class="prose-line"><slot :text="scene.text">{{scene.text}}</slot></div>
      <figure v-else-if="scene.url" class="art" :class="{portrait:scene.kind==='立绘'}">
        <button type="button" :aria-label="'放大查看 '+scene.name" @click="emit('preview',source(scene.url),scene.name)">
          <img :src="source(scene.url)" :alt="scene.name" loading="lazy" referrerpolicy="no-referrer"
            @error="($event.target as HTMLImageElement).hidden=true"/>
          <span>{{scene.name}} <i>⤢</i></span>
        </button>
      </figure>
      <section v-else class="letter" :data-channel="scene.kind" :aria-label="scene.kind+' '+scene.name">
        <header>
          <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round">
            <path v-if="scene.kind==='QQ'" d="M3 20v-1a6 5 0 0 1 12 0v1M9 12a4 4 0 1 1 0-8 4 4 0 0 1 0 8M16 5a3.5 3.5 0 0 1 0 7m1 2q5 0 5 6"/>
            <path v-else-if="scene.kind==='传音'" d="M2 11 22 3l-8 18-3-7-9-3Zm9 3L22 3"/>
            <path v-else d="M14 13a8 7 0 0 1-6 .5l-4 2 1-3A6 6 0 1 1 16 8M21 19l1 3-4-2a6 5 0 1 1 3-1Z"/>
          </svg>
          <b>{{scene.name}}</b><small>{{scene.kind==='QQ'?'QQ 群聊':scene.kind==='微信'?'微信私信':'玉简传音'}}</small>
        </header>
        <div class="thread">
          <div v-for="(m,i) in scene.items" :key="m.at" class="line" :class="{again:i && m.sender===scene.items[i-1].sender}">
            <div v-if="m.kind==='定位'" class="place">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>
              <div><small>共享位置</small><strong>{{m.text}}</strong></div>
            </div>
            <template v-else>
              <span class="monogram" aria-hidden="true" :style="{'--tone':tint(m.sender||'')}">{{Array.from(m.sender||'')[0]}}</span>
              <div><small v-if="scene.kind==='QQ'">{{m.sender}}</small><p>{{m.text}}</p></div>
            </template>
          </div>
        </div>
        <button v-if="!live" type="button" class="respond" @click="emit('fill',scene.kind==='QQ'?'在「'+scene.name+'」群里回复：':'通过'+scene.kind+'回复'+scene.name+'：')">↩　回复{{scene.kind==='QQ'?'群聊':scene.name}}</button>
      </section>
    </template>
    <details v-if="rows.length" class="recap">
      <summary><span aria-hidden="true">✧</span> 此刻状态 <small>{{record.missing?.length?'部分未更新':rows.length+' 项'}}</small></summary>
      <dl>
        <div v-for="[key,val] of rows" :key="key"><dt>{{key}}</dt><dd>{{val||'待确认'}}<small v-if="record.missing?.includes(key)">{{val?'沿用上次':'本轮未提供'}}</small></dd></div>
      </dl>
    </details>
    <small v-if="record.rejected" class="note">部分内容未通过角色卡校验，已保留其余剧情。</small>
  </div>
</template>
<style scoped>
.story-run{color:var(--xm-ink);overflow-wrap:anywhere;min-width:0;line-height:1.85}
.prose-line{white-space:pre-wrap}
.story-run button{color:inherit;cursor:pointer;font:inherit;border:0;background:transparent;padding:0;min-width:0;min-height:0;max-width:100%;transition:color .16s,background-color .16s}
.letter,.recap{--accent:var(--xm-shine);--veil:color-mix(in srgb,var(--accent) 8%,transparent);background:linear-gradient(125deg,var(--veil),transparent 75%),color-mix(in srgb,var(--xm-surface) 60%,transparent);border:1px solid color-mix(in srgb,var(--accent) 18%,transparent);border-radius:17px;max-width:100%;margin:1em 0;overflow:hidden;line-height:1.6}
.letter{width:min(100%,31em);font-size:max(.94em,15px)}
.letter[data-channel=微信]{--accent:color-mix(in srgb,#33bd8b 64%,var(--xm-ink))}
.letter[data-channel=QQ]{--accent:color-mix(in srgb,#63a9ff 65%,var(--xm-ink))}
.letter[data-channel=传音]{--accent:color-mix(in srgb,#cb9851 62%,var(--xm-ink));border-radius:5px 19px;background:linear-gradient(125deg,var(--veil),transparent),var(--xm-surface)}
.letter header{display:flex;gap:10px;align-items:center;padding:13px 17px 10px;border-bottom:1px solid var(--veil);position:static;background:none;height:auto}
.letter header b{flex:1;min-width:0;line-height:1.5}
.letter svg{width:21px;height:21px;flex:none;color:var(--accent)}
.story-run small{font-size:13px;color:var(--xm-sub);letter-spacing:.02em}
.thread{padding:14px 16px 13px;display:grid;gap:13px;max-height:24em;overflow:auto;scrollbar-width:thin;grid-template-columns:minmax(0,1fr)}
.line{display:flex;gap:11px;align-items:flex-start}
.monogram{width:34px;height:34px;display:grid;place-items:center;flex:none;border-radius:11px;background:linear-gradient(135deg,hsl(var(--tone) 38% 49%),hsl(calc(var(--tone) + 36) 46% 29%));font-size:15px;color:white;font-weight:600}
.line div{min-width:0}
.line small{display:block;margin:-3px 0 3px}
.line p{margin:0;padding:7px 13px;line-height:1.7;color:var(--xm-ink);background:color-mix(in srgb,var(--accent) 11%,transparent);border-radius:3px 14px 14px 14px}
.line.again{margin-top:-7px;padding-left:45px}
.again small,.again .monogram{display:none}
.place{display:flex;align-items:center;gap:12px;flex:1;padding:14px 16px;background:linear-gradient(95deg,var(--xm-surface),transparent),repeating-linear-gradient(33deg,var(--veil) 0 2px,transparent 2px 23px),repeating-linear-gradient(125deg,var(--veil) 0 3px,transparent 3px 35px),var(--veil);border-radius:12px}
.place svg{fill:var(--accent);width:26px;height:26px}
.place circle{fill:var(--xm-surface)}
.letter .respond{display:block;padding:6px 16px 11px;margin-left:auto;font-size:14px;color:var(--accent);white-space:normal}
.letter .respond:hover{text-decoration:underline}
.recap{border-radius:12px;margin:18px 0 0}
.recap summary{list-style:none;display:flex;align-items:center;gap:10px;cursor:pointer;padding:11px 16px;font-weight:550;font-size:.94em}
.recap summary::-webkit-details-marker{display:none}
.recap summary span{color:var(--accent);font-size:1.2em}
.recap summary small{margin-left:auto;font-weight:400}
.recap summary:after{content:'';width:7px;height:7px;border:solid currentColor;border-width:0 1.5px 1.5px 0;transform:rotate(45deg);margin:0 3px 4px}
.recap[open] summary:after{transform:rotate(225deg);margin:4px 3px 0}
.recap dl{margin:0;padding:0 17px 9px}
.recap dl div{border-top:1px solid var(--veil);display:grid;grid-template-columns:minmax(4em,25%) 1fr;gap:12px;padding:9px 0;font-size:.94em}
.recap dt{color:var(--xm-sub)}
.recap dd{margin:0;font-variant-numeric:tabular-nums}
.recap dd small{margin-left:8px}
.art{margin:18px auto;max-width:100%}
.art.portrait{width:min(100%,18em)}
.art button{width:100%;position:relative;display:block;overflow:hidden;border-radius:14px;background:var(--xm-surface)}
.art img:not([hidden]){width:100%;display:block;aspect-ratio:16/9;object-fit:contain}
.portrait img:not([hidden]){aspect-ratio:4/5}
.art span{display:flex;justify-content:space-between;align-items:center;padding:7px 13px;font-size:13px;color:var(--xm-sub)}
.art img[hidden]+span:before{content:'图片未能加载'}
.art button:hover span{color:var(--xm-ink)}
.art i{font-style:normal;font-size:18px}
.note{display:block;margin-top:8px}
</style>
