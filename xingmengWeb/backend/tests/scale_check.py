"""Optional large-fixture readback test. Run with pytest -q tests/scale_check.py -s."""
import uuid
import time
import pytest
from app.db.models import Card, StoryTurn, StoryBranch, Notification
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_volume(client,db_session):
    db=db_session
    h,_=await register_user(client,'volume_reader')
    uid=uuid.UUID((await client.get('/api/v1/me',headers=h)).json()['id'])
    for i in range(105):
        db.add(Card(author_id=uid,title=f'星海 {i}',slug=f'volume-{i}',visibility='public',first_message='夜色如水。'))
    for i in range(47):
        db.add(Notification(recipient_id=uid,category='like_fav',target_type='post',target_id=str(i),title=f'消息 {i}'))
    await db.commit()
    cards=[]
    for start in (0,100):
        cards.extend((await client.get(f'/api/v1/cards?limit=100&offset={start}')).json()['items'])
    assert len(cards)==len({x['id'] for x in cards})==105
    notes=[]
    for start in (0,40):
        notes.extend((await client.get(f'/api/v1/notifications?limit=40&offset={start}',headers=h)).json()['items'])
    assert len(notes)==len({n['id'] for n in notes})==47
    async def count():
        return (await client.get('/api/v1/notifications/summary',headers=h)).json()['total_unread']
    assert await count()==47
    await client.post('/api/v1/notifications/mark-read',headers=h,json={'notification_ids':[notes[0]['id']]})
    assert await count()==46
    await client.post('/api/v1/notifications/mark-read',headers=h,json={})
    assert await count()==0
    s=(await client.post('/api/v1/sessions',headers=h,json={'card_id':cards[0]['id'],'opening_text':'夜色如水。'})).json()
    path='/api/v1/sessions/'+s['id']+'/turns'
    start=(await client.get(path,headers=h)).json()
    branch=await db.get(StoryBranch,uuid.UUID(start['branch_id']))
    prev=branch.head_turn_id
    for i in range(2,1002):
        ident=uuid.uuid4()
        msg='我站在海边。' if i%2==0 else '她望着远处的灯塔。'*60+'<details><summary>此刻</summary>海边</details>'
        db.add(StoryTurn(id=ident,session_id=branch.session_id,branch_id=branch.id,parent_turn_id=prev,
                         turn_index=i,role='user' if i%2==0 else 'assistant',revision=1,raw_content=msg,narrative_text=msg))
        prev=ident
    await db.flush()
    branch.head_turn_id=prev
    branch.turn_count=1001
    await db.commit()
    stamp=time.perf_counter()
    response=await client.get(path,headers=h)
    items=response.json()['items']
    elapsed=time.perf_counter()-stamp
    assert [t['turn_index'] for t in items]==list(range(1,1002))
    assert items[-1]['raw_content']==msg
    print('105 cards, 47 notifications (47 -> 46 -> 0 unread), 500 pairs + opening. ASGI GET',len(response.content),'bytes',round(elapsed,3),'s')
