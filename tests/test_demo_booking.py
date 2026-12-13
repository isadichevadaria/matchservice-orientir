from unittest.mock import Mock
import pytest
from fastapi import HTTPException
from app.services import booking
from app.routers import admin
from app.schemas import DirectionIn

@pytest.mark.parametrize('record, code', [(None,404),({'user_id':2},404),({'user_id':1,'status':'new','payment_status':'not_due'},409),({'user_id':1,'status':'cancelled','payment_status':'cancelled'},409)])
def test_payment_denied(monkeypatch, record, code):
    monkeypatch.setattr(booking,'row',Mock(return_value=record))
    write=Mock(); monkeypatch.setattr(booking,'execute',write)
    with pytest.raises(HTTPException) as exc: booking.demo_pay(Mock(),{'id':1},4)
    assert exc.value.status_code==code
    write.assert_not_called()

def test_payment_accepted_and_idempotent(monkeypatch):
    app={'user_id':1,'status':'accepted','payment_status':'pending'}
    monkeypatch.setattr(booking,'row',Mock(return_value=app))
    write=Mock(); monkeypatch.setattr(booking,'execute',write)
    monkeypatch.setattr(booking,'get_application',Mock(return_value={'id':4}))
    assert booking.demo_pay(Mock(),{'id':1},4)=={'id':4}
    assert write.call_args.kwargs['link'].startswith('/meeting.html?room=')
    app['payment_status']='paid_demo'; write.reset_mock()
    booking.demo_pay(Mock(),{'id':1},4); write.assert_not_called()

def test_direction_rename(monkeypatch):
    read=Mock(side_effect=[{'specialist_type':'mentor','category':'area'},{'id':1,'name':'Новая тема'}])
    monkeypatch.setattr(admin,'row',read)
    assert admin.update_direction(1,DirectionIn(specialist_type='mentor',category='area',name='Новая тема'),{},Mock())['name']=='Новая тема'

def test_direction_type_change_denied(monkeypatch):
    monkeypatch.setattr(admin,'row',Mock(return_value={'specialist_type':'mentor','category':'area'}))
    with pytest.raises(HTTPException) as exc: admin.update_direction(1,DirectionIn(specialist_type='psychologist',category='topic',name='Новая тема'),{},Mock())
    assert exc.value.status_code==400
