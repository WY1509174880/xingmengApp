import pytest
import json
from tests.conftest import register_user

@pytest.mark.asyncio
async def test_import_private_favorites_ratings_and_worldbook(client):
    a,_=await register_user(client,'creator_a')
    b,_=await register_user(client,'player_b')
    data={"spec":"chara_card_v2","spec_version":"2.0","data":{"name":"云海修仙","description":"剑修","first_mes":"剑气穿云。","tags":["修仙"]}}
    r=await client.post('/api/v1/cards/import/st',headers=a,files={'file':('sample.json',json.dumps(data).encode(),'application/json')})
    assert r.status_code==201
    card=r.json()
    assert (card['visibility'],card['card_genre'])==('draft','修仙')
    cid=card['id']
    p='/api/v1/cards/'+cid
    assert (await client.get('/api/v1/cards')).json()['items']==[]
    assert (await client.get('/api/v1/me/cards',headers=a)).json()['items'][0]['id']==cid
    assert (await client.get(p,headers=b)).status_code in (403,404)
    assert (await client.post('/api/v1/sessions',headers=b,json={'card_id':cid})).status_code==404
    assert (await client.patch(p,headers=a,json={'visibility':'public'})).status_code==200
    for who,status in [(a,201),(b,403)]:
        assert (await client.post(p+'/worldbook',headers=who,json={'title':'古城','content':'云城'})).status_code==status
    for reaction,count in [('like',0),('favorite',1),('favorite',0)]:
        assert (await client.post('/api/v1/reactions/toggle',headers=b,json={'target_type':'card','target_id':cid,'reaction':reaction})).status_code==200
        assert len((await client.get('/api/v1/me/favorites',headers=b)).json()['items'])==count
    assert (await client.get(p+'/comments')).json()['ratings']=={}
    await client.post(p+'/comments',headers=b,json={'content':'很好玩','rating':4,'tag':'体验'})
    assert (await client.get(p+'/comments')).json()['ratings']=={'4':1}

@pytest.mark.asyncio
async def test_studio_and_cg_ownership(client):
    a,_=await register_user(client,'studio_a')
    b,_=await register_user(client,'reader_b')
    c=(await client.post('/api/v1/cards',headers=a,json={'title':'旅途','first_message':'你好','system_prompt':'讲故事','visibility':'draft'})).json()
    path='/api/v1/ai-studio/projects'
    pid=(await client.post(path,headers=a,json={'draft_json':{'title':'旅途'}})).json()['id']
    p=path+'/'+pid
    assert (await client.get(p,headers=b)).status_code==404
    assert (await client.patch(p,headers=a,json={'target_card_id':c['id']})).status_code==200
    assert (await client.post(p+'/generate-pack',headers=a)).status_code==201
    assert len((await client.get(p,headers=a)).json()['jobs'])==12
    assert (await client.post(p+'/generate-pack',headers=a)).status_code==409
    s=(await client.post('/api/v1/sessions',headers=a,json={'card_id':c['id'],'opening_payload':{'player_name':'风'},'enabled_mod_ids':['none']})).json()
    q='/api/v1/sessions/'+s['id']
    assert (await client.get(q,headers=a)).json()['enabled_mod_ids']==['none']
    t=(await client.get(q+'/turns',headers=a)).json()['items'][0]
    assert (await client.post(q+'/turns/'+t['id']+'/freeze-cg',headers=a,json={'execute_inline':True})).status_code==201
    assert (await client.get(q+'/cg',headers=b)).status_code==404
    assert (await client.get(q+'/cg',headers=a)).json()['items'][0]['turn_id']==t['id']

@pytest.mark.asyncio
async def test_production_does_not_fall_back_to_fake_answers(db_session,monkeypatch):
    import importlib
    stories=importlib.import_module('app.modules.stories.router')
    monkeypatch.setattr(stories.get_settings(),'app_env','production')
    with pytest.raises(stories.AppError) as exc:
        await stories._resolve_provider_config(db_session,'unavailable-model')
    assert exc.value.code=='MODEL_UNAVAILABLE'
