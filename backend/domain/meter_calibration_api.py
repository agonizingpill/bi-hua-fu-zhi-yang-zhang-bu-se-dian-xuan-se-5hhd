from fastapi import APIRouter, Depends

from core.auth import actor, allow
from core.audit import record
from core.records import get, scan
from core.db import transaction
from domain import meter_calibration_service as service
from domain.meter_calibration_model import calibration_batches, calibration_chips, meter_trials
from domain.meter_calibration_schemas import (
    AcceptTrial, ActivateCalibration, ResampleTrial, SubmitCalibration)

router = APIRouter()


@router.get('/meter_calibration/batches')
def list_batches(user=Depends(actor)):
    with transaction() as conn:
        return scan(conn, calibration_batches)


@router.get('/meter_calibration/chips')
def list_chips(user=Depends(actor)):
    with transaction() as conn:
        return scan(conn, calibration_chips)


@router.get('/meter_calibration/trials')
def list_trials(user=Depends(actor)):
    with transaction() as conn:
        return scan(conn, meter_trials)


@router.get('/meter_calibration/workbench/{receipt}')
def workbench(receipt: str, user=Depends(actor)):
    with transaction() as conn:
        trial = service.lookup_receipt(conn, user, receipt)
        return {'trial': trial,
                'batch': None if trial['batch'] is None
                else get(conn, calibration_batches, trial['batch'])}


@router.post('/meter_calibration/submit')
def submit_calibration(data: SubmitCalibration, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.submit_calibration(conn, user, data)
        record(conn, user, 'meter_calibration.submit')
        return output


@router.post('/meter_calibration/activate')
def activate_calibration(data: ActivateCalibration, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.activate_calibration(conn, user, data)
        record(conn, user, 'meter_calibration.activate')
        return output


@router.post('/meter_calibration/first-trial')
def first_trial(data: AcceptTrial, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.accept_first_trial(conn, user, data)
        record(conn, user, 'meter_calibration.first_trial')
        return output


@router.post('/meter_calibration/resample')
def resample(data: ResampleTrial, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.resample_trial(conn, user, data)
        record(conn, user, 'meter_calibration.resample')
        return output
