"""Idempotent bootstrap seed script for Xingmeng Web (run via: python -m app.seed)."""
from __future__ import annotations

import asyncio
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_session_factory, init_db
from app.db.models import (
    AppRelease,
    BillingPlan,
    Card,
    CardMod,
    CardTaxonomy,
    ImageProvider,
    ImageWorkflow,
    LlmModel,
    LlmProvider,
    OpsBanner,
    User,
)
from app.modules.billing.service import ensure_wallet
from app.modules.preflight.engine import OFFICIAL_GENRE_TEMPLATES
from app.shared.security import hash_password

SHEN_OPENING_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><style>
  body { margin: 0; padding: 24px; font-family: system-ui, sans-serif; color: #eef2ff;
         background: linear-gradient(135deg, #131b2e 0%, #1c243d 100%); }
  .panel { border: 1px solid rgba(255,255,255,.14); border-radius: 14px; padding: 20px; background: rgba(12,18,34,.55); }
  label { display: block; font-size: 13px; opacity: .82; margin: 12px 0 4px; }
  input, select { width: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 10px;
                  border: 1px solid rgba(255,255,255,.16); background: rgba(255,255,255,.06); color: #fff; }
  button { margin-top: 16px; width: 100%; padding: 12px; border: 0; border-radius: 10px;
           background: #f5b971; color: #161822; font-weight: 700; cursor: pointer; }
</style></head><body>
  <div class="panel">
    <h2 style="margin:0 0 6px">沈知遥 · 开局设定</h2>
    <p style="margin:0 0 12px;opacity:.75;font-size:13px">零阉割创作者自定义开局页示例（支持表单与脚本直连主站）</p>
    <label>玩家身份</label><input id="role" value="学长" />
    <label>初始服装</label>
    <select id="outfit"><option value="休闲服">休闲服</option><option value="西装校服">西装校服</option></select>
    <label>开场地点</label><input id="place" value="街角咖啡店" />
    <button id="go" type="button">进入聊天</button>
  </div>
  <script>
    document.getElementById('go').addEventListener('click', () => {
      const role = document.getElementById('role').value;
      const outfit = document.getElementById('outfit').value;
      const place = document.getElementById('place').value;
      window.Xingmeng.startStory({
        opening_text: `【人物设定】\\n玩家身份：${role}\\n初始服装：${outfit}\\n开场地点：${place}\\n\\n坐在她对面的是她男友，咖啡送来时他把糖包撕开一个角，却始终没有倒进去。`,
        structured_fields: { role, outfit, place }
      });
    });
  </script>
</body></html>"""


async def seed_all(db: AsyncSession) -> dict[str, int]:
    created = {"users": 0, "llm_providers": 0, "image_providers": 0, "cards": 0, "mods": 0}

    # 1. Default Super Admin
    admin = await db.scalar(select(User).where(User.username == "admin"))
    if admin is None:
        admin = User(
            username="admin",
            nickname="星梦管理员",
            password_hash=hash_password("XingmengAdmin#2026"),
            role="super_admin",
            pro_tier="pro_max",
        )
        db.add(admin)
        await db.flush()
        await ensure_wallet(db, admin.id, welcome_bonus=Decimal("9999.0000"))
        created["users"] += 1

    # 2. LLM Providers (Unified Relay + Local vLLM placeholder)
    relay = await db.scalar(select(LlmProvider).where(LlmProvider.code == "relay-default"))
    if relay is None:
        relay = LlmProvider(
            code="relay-default",
            name="统一 OpenAI 兼容中转",
            provider_type="openai_compat",
            base_url="https://api.openai.com/v1",
            api_key_encrypted="",
            max_concurrency=30,
            is_enabled=False,  # Enable after setting real key in Admin Console
        )
        db.add(relay)
        await db.flush()
        db.add(
            LlmModel(
                provider_id=relay.id,
                model_key="gemini-3.8-flash-1",
                upstream_model="gemini-3.8-flash-1",
                display_name="Gemini 3.8 Flash",
                purpose="chat",
                context_window=131072,
                supports_prefix_cache=True,
            )
        )
        created["llm_providers"] += 1

    local_llm = await db.scalar(select(LlmProvider).where(LlmProvider.code == "local-vllm"))
    if local_llm is None:
        local_llm = LlmProvider(
            code="local-vllm",
            name="本地 LLM (vLLM / Ollama 预留)",
            provider_type="local_openai",
            base_url="http://127.0.0.1:8001/v1",
            api_key_encrypted="",
            max_concurrency=2,
            timeout_sec=180,
            is_enabled=False,
        )
        db.add(local_llm)
        created["llm_providers"] += 1

    # Unified Small Model Provider: DeepSeek V4.1 Flash (memory_extract + preflight + summary)
    ds_small = await db.scalar(select(LlmProvider).where(LlmProvider.code == "deepseek-flash-official"))
    if ds_small is None:
        ds_small = LlmProvider(
            code="deepseek-flash-official",
            name="DeepSeek V4.1 Flash（小模型统一路由：记忆/预检/摘要）",
            provider_type="deepseek_native",
            base_url="https://api.deepseek.com",
            api_key_encrypted="",
            max_concurrency=40,
            timeout_sec=60,
            is_enabled=False,  # Fill DeepSeek API Key in Admin Console to enable
        )
        db.add(ds_small)
        await db.flush()
        db.add(
            LlmModel(
                provider_id=ds_small.id,
                model_key="deepseek-flash-memory",
                upstream_model="deepseek-flash",
                display_name="DeepSeek V4.1 Flash (记忆抽取/摘要)",
                purpose="memory_extract",
                context_window=1048576,
                supports_prefix_cache=True,
                price_input_per_1k=Decimal("0.0200"),
                price_cached_input_per_1k=Decimal("0.0050"),
                price_output_per_1k=Decimal("0.0600"),
            )
        )
        db.add(
            LlmModel(
                provider_id=ds_small.id,
                model_key="deepseek-flash-preflight",
                upstream_model="deepseek-flash",
                display_name="DeepSeek V4.1 Flash (剧情预检)",
                purpose="preflight",
                context_window=1048576,
                supports_prefix_cache=True,
                price_input_per_1k=Decimal("0.0200"),
                price_cached_input_per_1k=Decimal("0.0050"),
                price_output_per_1k=Decimal("0.0600"),
            )
        )
        created["llm_providers"] += 1

    # Main LLM Provider from APP ZIP (deploy/xm067/compose.yaml): web2api -> gemini-4-neon & gemini-4-carbon
    web2api = await db.scalar(select(LlmProvider).where(LlmProvider.code == "web2api-primary"))
    if web2api is None:
        web2api = LlmProvider(
            code="web2api-primary",
            name="星梦主力中转 (web2api · Gemini 4)",
            provider_type="openai_compat",
            base_url="http://127.0.0.1:8088/web2api/v1",
            api_key_encrypted="",
            max_concurrency=30,
            timeout_sec=330,
            is_enabled=False,  # Enable in Admin Console when local web2api :8088 is running
        )
        db.add(web2api)
        await db.flush()
        db.add(
            LlmModel(
                provider_id=web2api.id,
                model_key="gemini-4-neon",
                upstream_model="gemini-4-neon",
                display_name="Gemini 4 Neon",
                purpose="chat",
                context_window=1048576,
                supports_prefix_cache=True,
                price_input_per_1k=Decimal("0.1000"),
                price_cached_input_per_1k=Decimal("0.0250"),
                price_output_per_1k=Decimal("0.3000"),
            )
        )
        db.add(
            LlmModel(
                provider_id=web2api.id,
                model_key="gemini-4-carbon",
                upstream_model="gemini-4-carbon",
                display_name="Gemini 4 Carbon (Pro)",
                purpose="chat",
                context_window=1048576,
                supports_prefix_cache=True,
                is_pro_only=True,
                price_input_per_1k=Decimal("0.2000"),
                price_cached_input_per_1k=Decimal("0.0500"),
                price_output_per_1k=Decimal("0.6000"),
            )
        )
        created["llm_providers"] += 1

    # 3. Image Providers (Local Qwen-Image2 Primary + ComfyUI Fallback)
    qwen_img = await db.scalar(select(ImageProvider).where(ImageProvider.code == "local-qwen-image2"))
    if qwen_img is None:
        qwen_img = ImageProvider(
            code="local-qwen-image2",
            protocol="ai-stack-jobs-v1",
            endpoint="http://127.0.0.1:19001/rp/v1/jobs",
            priority=1,
            max_concurrency=1,
            timeout_sec=900,
            is_enabled=False,
        )
        db.add(qwen_img)
        await db.flush()
        db.add(
            ImageWorkflow(
                provider_id=qwen_img.id,
                workflow_key="qwen_image_21_edit1",
                upstream_model="qwen_image_21",
                operation="edit",
                reference_count=1,
                size="1024x1024",
            )
        )
        created["image_providers"] += 1

    comfy_img = await db.scalar(select(ImageProvider).where(ImageProvider.code == "local-comfy-fallback"))
    if comfy_img is None:
        comfy_img = ImageProvider(
            code="local-comfy-fallback",
            protocol="comfy-workflow-png",
            endpoint="http://127.0.0.1:8188/prompt",
            priority=2,
            max_concurrency=1,
            timeout_sec=600,
            is_enabled=False,
        )
        db.add(comfy_img)
        created["image_providers"] += 1

    # 4. Official 3 Genre Story-Check MODs
    for genre, checks in OFFICIAL_GENRE_TEMPLATES.items():
        mod_name = f"官方剧情检查 · {genre}"
        exists = await db.scalar(
            select(CardMod).where(CardMod.name == mod_name, CardMod.is_official.is_(True))
        )
        if exists is None:
            db.add(
                CardMod(
                    card_id=None,
                    mod_type="preflight_check",
                    name=mod_name,
                    author_id=admin.id,
                    config_json={"genre": genre, "checks": checks},
                    is_official=True,
                    is_default_enabled=False,
                )
            )
            created["mods"] += 1

    # 5. Flagship Demo Cards (Native Theater 《末班车前》 + Zero-Sanitize Opening 《沈知遥》)
    if await db.scalar(select(Card).where(Card.slug == "before-last-train")) is None:
        db.add(
            Card(
                author_id=admin.id,
                slug="before-last-train",
                title="末班车前 · 林晚",
                subtitle="海边无人小站 · 信息不对称互动剧场",
                summary="雨夜末班车前 18 分钟，你口袋里藏着她不知道的第二张返程车票。",
                card_mode="native_theater",
                card_genre="mystery",
                tags=["原生剧场", "信息不对称", "悬疑情感"],
                system_prompt="你是林晚，在海边无人车站等待末班车。严守知情边界：未出示车票前绝不提前知晓。",
                first_message="雨棚滴水的声音很慢，她抱着旧画夹看向漆黑的铁轨尽头。",
                memory_policy="xingmeng_native",
                default_preflight_mode="standard",
                planted_threads_json=[
                    {"kind": "secret", "one_liner": "林晚包里其实藏着七年前的旧车票根", "player_visible": False},
                    {"kind": "promise", "one_liner": "末班车发车前说出真正的告别理由", "player_visible": True},
                ],
                theater_manifest_json={
                    "initial_stage": {"bg": "rain_station", "sprites": [{"char": "林晚", "expr": "neutral"}]},
                    "private_props": [{"key": "last_train_ticket", "fact_text": "玩家口袋里藏着两张返程车票"}],
                },
                recommend_weight=100,
                visibility="public",
            )
        )
        created["cards"] += 1

    if await db.scalar(select(Card).where(Card.slug == "shen-zhiyao")) is None:
        db.add(
            Card(
                author_id=admin.id,
                slug="shen-zhiyao",
                title="沈知遥 · 学生会长",
                subtitle="全表情立绘 · 创作者自定义开局页示例",
                summary="S 市大学学生会长，展示零阉割自定义开局页与长篇状态承接。",
                card_mode="classic_rp",
                card_genre="romance",
                tags=["长篇互动", "定制开局页", "情感"],
                system_prompt="你是 S 市大学学生会长沈知遥，克制冷静，情绪转变需要充分铺垫。",
                first_message="街角咖啡店，周日下午。",
                opening_html=SHEN_OPENING_HTML,
                memory_policy="hybrid_augment",
                default_preflight_mode="standard",
                recommend_weight=90,
                visibility="public",
            )
        )
        created["cards"] += 1

    # 5b. Full Web5 Showcase Cards (DB-first Explore & Ranking catalog)
    web5_showcase_cards = [
        ("summer-breeze-xiacheng", "夏澄", "风经过的夏天", "治愈", "sky.png", ["久别重逢", "原生剧场"], "native_theater", "海边小城的插画师。每年夏末，她都会在无人车站画下最后一趟列车。", "风把你的纸飞机，送回了七年前的站台。", 96, 186, 92),
        ("spring-flower-linzhi", "林栀", "春日花事", "恋爱", "ref1.jpg", ["日常陪伴"], "classic_rp", "街角花店的主人，习惯把没能说出口的话写进花束的卡片。", "花店打烊前，她留了最后一枝花给你。", 88, 142, 75),
        ("fog-harbor-keeper", "守秘人", "雾港夜航", "悬疑", "shen.jpg", ["慢热", "原生剧场"], "native_theater", "守着旧灯塔的男人。暴雨封港那晚，他从海里捞起一只属于你的行李箱。", "灯塔亮起时，那封信又出现了。", 85, 165, 84),
        ("zero-weightless-echo", "零", "失重回声", "科幻", "cyber.jpg", ["双向救赎"], "classic_rp", "失联七年的领航员，带着一段无法读取的记忆重新上线。", "她记得每一次被重置的黄昏。", 82, 128, 63),
        ("crimson-lounge-wenying", "闻莺", "赤酒夜话", "都市", "queen.jpg", ["心动瞬间"], "classic_rp", "私人酒廊的主人，能从你挑选的酒里猜出一个秘密。", "午夜过后，她只接待一位客人。", 80, 118, 58),
        ("clear-sky-radio-luyu", "陆屿", "晴空电台", "治愈", "ref2.jpg", ["日常陪伴"], "classic_rp", "在沿海公路旅行的音乐制作人，正在收集一百种海浪声。", "收音机里传来一首你没写完的歌。", 78, 95, 49),
        ("forest-elegy-evelyn", "伊芙琳", "森之遗歌", "奇幻", "immortal.jpg", ["久别重逢"], "classic_rp", "守了千年长明灯的故人，终于等到你的脚步声。", "白荆回廊的钟声再次响起。", 76, 110, 54),
        ("neon-chase-jiangran", "江燃", "霓虹追迹", "科幻", "garnet.jpg", ["双向救赎"], "classic_rp", "游走在城际边界的信使，最后一份委托与你有关。", "雨停之前，一起逃出这座城市。", 74, 102, 47),
        ("innocent-defense-gu", "顾怀瑾", "无罪辩护", "都市", "lawyer.jpg", ["慢热"], "classic_rp", "不肯放弃旧案的律师，在法院门口与你重逢。", "最后一份证词，来自七年前。", 72, 88, 41),
        ("moonshadow-pact-ling", "绫", "月影契约", "奇幻", "witch.jpg", ["心动瞬间"], "classic_rp", "收藏遗失梦境的魔女，正在寻找一段属于自己的记忆。", "她在月光下喊出了你的真名。", 70, 96, 44),
        ("night-shift-call-xu", "许知行", "夜班来电", "悬疑", "doctor.jpg", ["慢热"], "classic_rp", "值夜班的医生，发现走廊尽头多了一扇门。", "深夜病房的电话响了。", 68, 84, 39),
    ]
    for slug, title, sub, genre, cover, tags, mode, summary, first_msg, weight, plays, likes in web5_showcase_cards:
        if await db.scalar(select(Card).where(Card.slug == slug)) is None:
            db.add(
                Card(
                    author_id=admin.id,
                    slug=slug,
                    title=title,
                    subtitle=sub,
                    summary=summary,
                    cover_url=cover,
                    card_mode=mode,
                    card_genre=genre,
                    tags=tags,
                    system_prompt=f"你是{title}（{sub}）。{summary}请始终保持角色性格与场景连续。",
                    first_message=first_msg,
                    memory_policy="xingmeng_native" if mode == "native_theater" else "hybrid_augment",
                    default_preflight_mode="standard",
                    recommend_weight=weight,
                    stats_plays=plays,
                    stats_likes=likes,
                    visibility="public",
                )
            )
            created["cards"] += 1

    # 6. Sample Android APP Releases (1.0.0 Full + 1.1.0 Gray 20%)
    if await db.scalar(select(AppRelease).where(AppRelease.platform == "android", AppRelease.version_code == 10000)) is None:
        db.add(
            AppRelease(
                platform="android",
                version_name="1.0.0",
                version_code=10000,
                min_supported_version_code=10000,
                rollout_mode="full",
                gray_percent=100,
                download_url="https://cdn.xingmeng.app/releases/xingmeng-android-1.0.0.apk",
                release_notes="星梦 Android 1.0 正式版：原生剧场与长篇双形态、星轨分叉、记忆透视。",
                is_force_update=False,
                status="published",
            )
        )
        db.add(
            AppRelease(
                platform="android",
                version_name="1.1.0-beta",
                version_code=10100,
                min_supported_version_code=10000,
                rollout_mode="gray",
                gray_percent=20,
                gray_whitelist=["web5_demo"],
                download_url="https://cdn.xingmeng.app/releases/xingmeng-android-1.1.0-beta.apk",
                release_notes="灰度体验：原生剧场预加载提速 40%，支持离线成书阅读。",
                is_force_update=False,
                status="published",
            )
        )

    # 7. Default Taxonomies (Genres + Featured Tags), Ops Banners & Billing Plans
    default_taxonomies = [
        ("genre", "恋爱", "romance", 1, True),
        ("genre", "治愈", "healing", 2, True),
        ("genre", "悬疑", "mystery", 3, True),
        ("genre", "都市", "urban", 4, False),
        ("genre", "奇幻", "fantasy", 5, False),
        ("genre", "科幻", "scifi", 6, False),
        ("genre", "修仙", "xianxia", 7, False),
        ("tag", "原生剧场", "native-theater", 1, True),
        ("tag", "信息不对称", "info-asymmetry", 2, True),
        ("tag", "定制开局页", "custom-opening", 3, True),
        ("tag", "久别重逢", "reunion", 4, False),
        ("tag", "双向救赎", "redemption", 5, False),
    ]
    for kind, name, slug, order, featured in default_taxonomies:
        if await db.scalar(select(CardTaxonomy).where(CardTaxonomy.kind == kind, CardTaxonomy.name == name)) is None:
            db.add(CardTaxonomy(kind=kind, name=name, slug=slug, sort_order=order, is_featured=featured, is_enabled=True))

    if await db.scalar(select(OpsBanner).where(OpsBanner.title == "末班车前 · 原生互动剧场")) is None:
        db.add(
            OpsBanner(
                title="末班车前 · 原生互动剧场",
                subtitle="信息不对称道具揭示 + 剧情检查 + 星轨分叉多结局",
                badge_text="旗舰原生剧场",
                image_url="station.png",
                target_type="card",
                target_value="before-last-train",
                platform="all",
                sort_order=1,
                is_enabled=True,
            )
        )

    default_plans = [
        ("stardust_600", "星尘轻享包 · 600 星尘", "stardust_pack", Decimal("6.00"), Decimal("600.0000"), None, 0, "com.xingmeng.pack600", "首充推荐", 1),
        ("stardust_3200", "星尘畅玩包 · 3200 星尘", "stardust_pack", Decimal("30.00"), Decimal("3200.0000"), None, 0, "com.xingmeng.pack3200", "超值加赠", 2),
        ("pro_monthly", "星梦 Pro 月卡（对话 8 折 + 赠 3000 星尘）", "pro_sub", Decimal("28.00"), Decimal("3000.0000"), "pro", 30, "com.xingmeng.pro.month", "最受欢迎", 3),
    ]
    for code, name, kind, price, amt, ptier, pdays, iap, badge, order in default_plans:
        if await db.scalar(select(BillingPlan).where(BillingPlan.code == code)) is None:
            db.add(
                BillingPlan(
                    code=code,
                    name=name,
                    plan_kind=kind,
                    price_cny=price,
                    stardust_amount=amt,
                    pro_tier=ptier,
                    pro_days=pdays,
                    iap_product_id=iap,
                    badge_text=badge,
                    sort_order=order,
                    is_enabled=True,
                )
            )

    await db.commit()
    return created


async def _main() -> None:
    init_db()
    factory = get_session_factory()
    async with factory() as db:
        res = await seed_all(db)
        print(f"Seed complete: {res}")


if __name__ == "__main__":
    asyncio.run(_main())
