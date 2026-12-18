"""School leaving and the alumni register."""
from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.services import attendance as att
from app.services import audit
from app.services.common import bad_request, conflict
from app.services.students import active_membership, close_enrolment, refresh_student_status

_ENROLMENT_STATUS = {
    "TRANSFERRED": "TRANSFERRED_OUT", "COMPLETED_PRIMARY": "COMPLETED", "COMPLETED_SECONDARY": "COMPLETED",
    "COMPLETED_SIXTH_FORM": "COMPLETED", "MOVED_ABROAD": "LEFT", "WITHDRAWN": "WITHDRAWN",
    "ELECTIVE_HOME_EDUCATION": "WITHDRAWN", "OTHER": "LEFT",
}
_END_REASON = {
    "TRANSFERRED": "TRANSFERRED_OUT", "COMPLETED_PRIMARY": "COMPLETED", "COMPLETED_SECONDARY": "COMPLETED",
    "COMPLETED_SIXTH_FORM": "COMPLETED", "WITHDRAWN": "WITHDRAWN", "ELECTIVE_HOME_EDUCATION": "WITHDRAWN",
}


def record_leaving(
    db: Session, principal, enrolment: m.Enrolment, leaving_date: date, reason: str, *,
    destination_name: str | None = None, destination_institution_id: uuid.UUID | None = None,
    destination_country: str | None = None, note: str | None = None, transfer_id: uuid.UUID | None = None,
    alumni_contact_consent: bool = False,
) -> m.LeavingRecord:
    if reason not in _ENROLMENT_STATUS:
        raise bad_request("Unknown leaving reason")
    if enrolment.status != "ACTIVE":
        raise conflict("This enrolment has already ended")
    if leaving_date < enrolment.start_date:
        raise bad_request("Leaving date precedes the enrolment start date")
    membership = active_membership(db, enrolment.id)
    final_yg = membership.year_group if membership else None
    final_class_id = membership.class_id if membership else None
    final_att = att.summary(db, m.AttendanceRecord.enrolment_id == enrolment.id)
    final_report_id = db.scalar(
        select(m.AcademicReport.id).where(
            m.AcademicReport.enrolment_id == enrolment.id, m.AcademicReport.status == "PUBLISHED"
        ).order_by(m.AcademicReport.created_at.desc()).limit(1)
    )
    close_enrolment(db, enrolment, leaving_date, _ENROLMENT_STATUS[reason], _END_REASON.get(reason, "LEFT"))
    record = m.LeavingRecord(
        student_id=enrolment.student_id, enrolment_id=enrolment.id, institution_id=enrolment.institution_id,
        leaving_date=leaving_date, leaving_reason=reason, reason_detail=note,
        destination_institution_id=destination_institution_id, destination_name=destination_name,
        destination_country=destination_country, final_year_group_id=final_yg.id if final_yg else None,
        final_class_id=final_class_id, final_attendance=final_att, final_report_id=final_report_id,
        transfer_id=transfer_id, recorded_by_id=principal.id if principal else None,
    )
    db.add(record)
    db.flush()
    if enrolment.enrolment_type == "MAIN":
        year = db.scalar(select(m.AcademicYear).where(
            m.AcademicYear.institution_id == enrolment.institution_id,
            m.AcademicYear.start_date <= leaving_date, m.AcademicYear.end_date >= leaving_date,
        ))
        existing = db.scalar(select(m.AlumniRecord).where(
            m.AlumniRecord.student_id == enrolment.student_id, m.AlumniRecord.institution_id == enrolment.institution_id
        ))
        if existing is None:
            db.add(m.AlumniRecord(
                student_id=enrolment.student_id, institution_id=enrolment.institution_id, leaving_record_id=record.id,
                cohort_label=year.label if year else str(leaving_date.year), leaving_year=leaving_date.year,
                final_year_group_name=final_yg.name if final_yg else None, contact_consent=alumni_contact_consent,
            ))
        else:
            existing.leaving_record_id = record.id
            existing.leaving_year = leaving_date.year
            existing.final_year_group_name = final_yg.name if final_yg else existing.final_year_group_name
        student = db.get(m.Student, enrolment.student_id)
        refresh_student_status(db, principal, student, "ALUMNI" if reason.startswith("COMPLETED") else "LEFT")
    db.flush()
    audit.record(db, principal, "leaving.record", "leaving_record", record.id, student_id=enrolment.student_id,
                 institution_id=enrolment.institution_id,
                 details={"reason": reason, "date": leaving_date.isoformat(), "destination": destination_name})
    return record
