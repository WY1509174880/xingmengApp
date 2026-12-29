<script setup lang="ts">
import {computed, nextTick, onMounted, ref} from 'vue'
import {useRouter} from 'vue-router'
import {api} from '../api/client'
import {appStore, hasMembership} from '../stores/app'

type Plan = {code:string;name:string;plan_kind:string;pro_tier:string;pro_days:number;price_cny:number;stardust_amount:number}
const router = useRouter()
const box = ref<HTMLDialogElement>()
const title = ref<HTMLElement>()
const page = ref<'plans'|'review'|'history'>('plans')
const pending = ref(false)
const failed = ref(false)
const feedback = ref('')
const signing = ref(false)
const selected = ref('')
const plans = ref<Plan[]>([])
const rate = ref<number>()
const history = ref<any[]>([])
const plan = computed(()=>plans.value.find(p=>p.code===selected.value))
const user = computed(()=>appStore.user)
const active = computed(()=>hasMembership(user.value))
const tier = (value:string)=>value==='pro_max'?'Pro Max':'Pro'
const date = (s:string)=>new Date(s).toLocaleDateString('zh-CN')
const price = (n:number)=>'¥'+n.toFixed(2)
const orderState:Record<string,string>={paid:'已支付',pending:'待支付',refunded:'已退款',cancelled:'已取消',failed:'失败',expired:'已过期'}
const label = computed(()=>active.value?'续订':'开通')
const discount = computed(()=>rate.value && rate.value<1 ? Number((rate.value*10).toFixed(2))+' 折' : '')
const account = appStore.user?.id

function close(){ box.value?.close() }
function change(step:typeof page.value){
  page.value=step
  feedback.value=''
  nextTick(()=>{title.value?.focus({preventScroll:true}); box.value?.scrollTo(0,0)})
}
async function load(){
  if(pending.value)return
  pending.value=true
  failed.value=false
  try{
    if(page.value==='history'){
      const data=await api.listMyOrders()
      history.value=data.items.filter(order=>order.pro_tier_granted)
    }else{
      const [catalog,profile]=await Promise.all([api.listPlans(),api.me()])
      if(account!==appStore.user?.id)return
      appStore.user=profile
      appStore.plans=catalog.items
      rate.value=catalog.pro_discount_rate
      plans.value=catalog.items.filter(p=>p.plan_kind==='pro_sub' && p.pro_tier && p.pro_days>0)
      selected.value=plans.value.find(p=>p.pro_tier===profile.pro_tier)?.code || plans.value[0]?.code || ''
    }
  }catch{failed.value=true}
  finally{pending.value=false}
}
async function signIn(){
  if(signing.value)return
  signing.value=true
  try{
    const reward=await api.dailyCheckin()
    feedback.value='签到成功，获得 '+reward.reward_stardust+' 星尘'
    if(account===appStore.user?.id && appStore.user.wallet)appStore.user.wallet.available_stardust=reward.balance_after
  }catch(e:any){feedback.value=e.message || '签到失败，请稍后重试'}
  finally{signing.value=false}
}
onMounted(()=>{box.value?.showModal();load()})
</script>

<template>
  <dialog ref="box" class="xm-membership" aria-labelledby="xm-membership-title" @click.self="close" @close="appStore.proModalOpen=false">
    <div class="member-inner">
      <header>
        <div class="member-kicker">✦　XINGMENG　 /　PRO</div>
        <h2 ref="title" tabindex="-1" id="xm-membership-title">{{page==='plans'?'会员权益与订阅':page==='review'?'核对订阅':'近期订阅记录'}}</h2>
        <button type="button" class="member-close" aria-label="关闭会员中心" @click="close">✕</button>
        <div class="member-status">{{active?'星梦 '+tier(user.pro_tier):user?.pro_expires_at?'会员已到期':'尚未开通会员'}}<span v-if="active && user?.pro_expires_at">　·　有效期至 {{date(user.pro_expires_at)}}</span></div>
      </header>
      <section>
        <div v-if="pending" class="member-note" role="status">正在同步会员信息…</div>
        <div v-else-if="failed" role="alert" class="member-line">加载失败，请稍后再试<button @click="load">重试</button></div>
        <template v-else-if="page==='plans'">
          <div class="member-line"><strong>选择会员套餐</strong><button @click="change('history');load()">订阅记录　›</button></div>
          <div v-if="plans.length" class="member-options" role="group" aria-label="会员套餐">
            <button v-for="p in plans" :key="p.code" :aria-pressed="selected===p.code" @click="selected=p.code">
              <span>{{rate == null ? p.name : p.name.replace(/[（(].*$/,'')}}　·　{{p.pro_days}} 天</span><b>{{price(p.price_cny)}}</b>
            </button>
          </div>
          <div v-else class="member-note">当前没有可选会员套餐。</div>
          <template v-if="plan">
            <div class="member-benefits">
              <div v-if="discount"><b>✦　对话 {{discount}}</b><div>适用于平台星尘计费的对话</div></div>
              <div v-else-if="rate == null"><b>✦　对话权益</b><div>套餐标注仅供参考，实际折扣待同步</div></div>
              <div v-if="plan.stardust_amount"><b>✧　赠 {{plan.stardust_amount.toLocaleString()}} 星尘</b><div>订阅生效后一次发放</div></div>
            </div>
            <div class="member-line">
              <span>当前仅供预览，支付暂未开放</span>
              <button class="member-main" @click="change('review')">{{label}}会员　›</button>
            </div>
          </template>
        </template>
        <template v-else-if="page==='review' && plan">
          <div class="member-line"><span>订阅账号</span><strong>@{{user.username}}</strong></div>
          <div class="member-line"><span>会员及期限</span><strong>星梦 {{tier(plan.pro_tier)}} · {{plan.pro_days}} 天</strong></div>
          <div v-if="plan.stardust_amount" class="member-line"><span>赠送星尘</span><strong>{{plan.stardust_amount.toLocaleString()}}</strong></div>
          <div class="member-line"><span>单次订阅金额</span><strong>{{price(plan.price_cny)}}</strong></div>
          <div class="member-note">本次仅预览，不创建订单、不扣款，也不会自动续费。</div>
          <div class="member-line"><button @click="change('plans')">‹　返回选套餐</button><button class="member-main" disabled>暂未开放支付</button></div>
        </template>
        <template v-else-if="page==='history'">
          <div v-for="order in history" :key="order.order_no" class="member-line">
            <span>{{date(order.created_at)}}　星梦 {{tier(order.pro_tier_granted)}}{{order.channel==='sandbox'?'（测试）':''}}</span>
            <strong>{{price(order.amount_cny)}}　{{orderState[order.status]||order.status}}</strong>
          </div>
          <div class="member-note">{{history.length?'显示最近 30 笔订单中的会员订阅。':'最近 30 笔订单中暂无会员订阅。'}}</div>
        </template>
        <button v-if="page==='history' && !pending" @click="change('plans');load()">‹　返回会员权益</button>
        <footer v-if="page==='plans'">
          <strong>✦ {{Number(user?.wallet?.available_stardust||0).toLocaleString()}} 星尘</strong>
          <button :disabled="signing" @click="signIn">每日签到</button>
          <button @click="close();appStore.ledgerModalOpen=true">查看流水</button>
          <button @click="close();router.push('/me?tab=models')">自带 API</button>
        </footer>
        <div v-if="feedback" role="status">{{feedback}}</div>
      </section>
    </div>
  </dialog>
</template>

<style scoped>
.xm-membership{padding:0;margin:auto;width:min(566px,94vw);max-height:91dvh;border:1px solid #a4b2e330;border-radius:26px;color:var(--xm-ink);background:#111a30;box-shadow:0 30px 90px #05081880;scrollbar-width:thin}
:global(body.light .xm-membership){background:#f7faff}
:global(body.sakura .xm-membership){background:#fff6fa}
.xm-membership::backdrop{background:#060919ad;backdrop-filter:blur(9px)}
header{padding:28px 30px 24px;background:linear-gradient(95deg,#0c142cf7,#11244583 63%,#11244512),url('/station.png') center 53%/cover;position:relative;color:#fff}
.member-kicker{font-size:11px;letter-spacing:2px;color:#f8d7a5;font-weight:700}
.xm-membership header h2{font-size:26px;margin:8px 0;outline:none!important;color:white!important}
.member-status{font-size:13px;color:#e2ebff}
section{padding:18px 28px 22px;font-size:14px}
button{font:inherit;border:0;background:transparent;color:var(--xm-shine);padding:6px 0;cursor:pointer}
button:not(:disabled):hover{filter:brightness(1.14);text-decoration:underline}
.member-close{position:absolute;right:16px;top:16px;background:#0b153eaa;color:white;border-radius:50%;width:36px;height:36px}
.member-line,footer,.member-options button{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;min-height:39px}
.member-options{display:grid;gap:10px;margin:10px 0}
.member-options button{border:1px solid #94aad74d;border-radius:15px;padding:12px 16px;color:var(--xm-ink);text-align:left}
.member-options button[aria-pressed=true]{border-color:var(--xm-shine);background:linear-gradient(110deg,#79cfff1a,#b9a6fa17)}
.member-options button[aria-pressed=true] span::before{content:'✓　';color:var(--xm-shine)}
.member-options b{font-size:20px;font-variant-numeric:tabular-nums}
.member-benefits{display:flex;flex-wrap:wrap;gap:18px;margin:22px 0}
.member-benefits>div{flex:1 1 180px}
.member-benefits b{font-size:16px}
.member-benefits div div,.member-line>span,.member-note{color:var(--xm-sub);font-size:13px;line-height:1.8}
.member-benefits div div{margin-top:5px}
.member-note{padding:14px 0}
.member-main{border-radius:30px;font-weight:700;background:linear-gradient(110deg,#ffe6b7,#ffc99d);color:#372515;padding:12px 23px}
.member-main:disabled{background:#a1abc525;color:var(--xm-sub);opacity:1;cursor:not-allowed}
footer{border-top:1px solid #92a4c538;margin-top:18px;padding-top:13px;font-size:13px}
footer strong{margin-right:auto}
</style>
