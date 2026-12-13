from .conftest import login

def test_direction_update(base_url, anon):
    admin=login(base_url,'admin@demo.ru','admin12345')
    import time
    name='Проверка '+str(time.time_ns())
    r=admin.post('/api/admin/directions', {'specialist_type':'mentor','category':'area','name':name})
    assert r.status_code==201,r.text
    path='/api/admin/directions/'+str(r.json()['id'])
    assert anon.put(path, {'specialist_type':'mentor','category':'area','name':name+' 2'}).status_code==401
    r=admin.put(path, {'specialist_type':'mentor','category':'area','name':name+' 2'})
    assert r.status_code==200 and r.json()['name']==name+' 2'

def test_demo_payment_lifecycle(new_client, directions, base_url):
    from .test_api import make_request
    from app.db import engine
    from sqlalchemy import text
    client, other = new_client(), new_client()
    req = make_request(client, directions)
    sid = req['recommendations'][0]['specialist_id']
    slot = client.get(f'/api/specialists/{sid}').json()['free_slots'][0]['id']
    r=client.post('/api/applications', {'request_id':req['id'],'specialist_id':sid,'slot_id':slot})
    assert r.status_code==201,r.text
    aid=r.json()['id']; path=f'/api/applications/{aid}'
    assert client.post(path+'/demo-pay').status_code==409
    assert other.post(path+'/demo-pay').status_code==404
    with engine.begin() as db:
        email=db.execute(text('SELECT u.email FROM specialist_profiles p JOIN users u ON u.id=p.user_id WHERE p.id=:id'),{'id':sid}).scalar()
    specialist=login(base_url,email,'demo12345')
    assert specialist.post(path+'/decision',{'decision':'accept'}).json()['payment_status']=='pending'
    paid=client.post(path+'/demo-pay').json()
    assert paid['payment_status']=='paid_demo' and paid['meeting_link'].startswith('/meeting.html?room=')
    assert client.post(path+'/demo-pay').json()['meeting_link']==paid['meeting_link']
    assert any(a['meeting_link']==paid['meeting_link'] for a in specialist.get('/api/applications').json() if a['id']==aid)
    cancelled=client.post(path+'/cancel').json()
    assert cancelled['payment_status']=='cancelled' and cancelled['meeting_link'] is None
    assert client.post(path+'/demo-pay').status_code==409
