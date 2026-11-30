"""Seed realistic demo data for local testing (safe to run again: it only adds what is missing).

Run from the project root:
    venv\\Scripts\\python.exe scripts\\seed_demo_data.py

Creates classes, dummy students (+ parents), subjects, teacher assignments, a clash-free timetable,
homework, exams, results and two weeks of attendance history. Existing rows are never changed.
Passwords: students student123, parents parent123 (local test values only).
"""
import os
import random
import sys
from datetime import date, time, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'dps_ravi.settings')

import django  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts.models import School, User  # noqa: E402
from academics.models import (  # noqa: E402
    Attendance, Class, Exam, HomeTask, ParentProfile, Result, StudentProfile, Subject,
    TeacherProfile, TeacherSubjectAssignment, TimetableSlot,
)

rng = random.Random(2026)
YEAR = '2026-2027'
TODAY = timezone.now().date()

school = School.objects.get(name='Royal International School System')
T = {t.user.username: t for t in TeacherProfile.objects.select_related('user')}

BOYS = ['Ahmad', 'Hamza', 'Bilal', 'Usman', 'Hassan', 'Hussain', 'Zain', 'Saad', 'Talha', 'Arham', 'Rayyan', 'Abdullah',
        'Haris', 'Danish', 'Faizan', 'Shahzaib', 'Moiz', 'Ibrahim', 'Umar', 'Ali']
GIRLS = ['Ayesha', 'Fatima', 'Zainab', 'Maryam', 'Hira', 'Iqra', 'Sana', 'Areeba', 'Mahnoor', 'Eman', 'Noor', 'Hafsa',
         'Laiba', 'Aiman', 'Kinza', 'Rimsha', 'Anaya', 'Zoya', 'Minahil', 'Alishba']
SURNAMES = ['Khan', 'Ahmed', 'Malik', 'Raza', 'Butt', 'Chaudhry', 'Sheikh', 'Qureshi', 'Siddiqui', 'Javed', 'Iqbal',
            'Anwar', 'Hashmi', 'Rana', 'Mirza', 'Abbasi']
FATHERS = ['Muhammad Akram', 'Tariq Mehmood', 'Khalid Hussain', 'Shahid Iqbal', 'Imran Ali', 'Naveed Anwar',
           'Asif Raza', 'Zahid Malik', 'Rashid Ahmed', 'Sajid Butt', 'Waseem Akhtar', 'Nadeem Abbas']

# class -> class teacher, and subject -> teacher for that class
PLAN = {
    ('9', 'A'): ('ahmed_khan', {'Mathematics': 'ahmed_khan', 'English': 'ahmed_khan', 'Physics': 'ahmed_khan',
                                'Chemistry': 'hassan.raza', 'Urdu': 'usman.ahmed', 'Computer Science': 'sara.raza'}),
    ('9', 'B'): ('fatima.ali', {'Mathematics': 'ahmed_khan', 'English': 'fatima.ali', 'Physics': 'hassan.raza',
                                'Chemistry': 'ayesha.malik', 'Urdu': 'usman.ahmed', 'Computer Science': 'sara.raza'}),
    ('10', 'A'): ('hassan.raza', {'Mathematics': 'ahmed_khan', 'English': 'fatima.ali', 'Physics': 'hassan.raza',
                                  'Chemistry': 'ayesha.malik', 'Urdu': 'usman.ahmed', 'Computer Science': 'sara.raza'}),
    ('10', 'B'): ('ayesha.malik', {'Mathematics': 'bilal.siddiqui', 'English': 'fatima.ali', 'Physics': 'hassan.raza',
                                   'Chemistry': 'ayesha.malik', 'Urdu': 'usman.ahmed', 'Computer Science': 'sara.raza'}),
    ('8', 'A'): ('sara.raza', {'Mathematics': 'bilal.siddiqui', 'English': 'zainab.iqbal', 'General Science': 'zainab.iqbal',
                               'Urdu': 'usman.ahmed', 'Computer Science': 'sara.raza', 'Islamiat': 'usman.ahmed'}),
}
ABBR = {'Mathematics': 'MATH', 'English': 'ENG', 'Physics': 'PHY', 'Chemistry': 'CHEM', 'Urdu': 'URDU',
        'Computer Science': 'CS', 'General Science': 'SCI', 'Islamiat': 'ISL'}
OLD_CODES = {('9', 'A', 'Mathematics'): 'MATH-9', ('9', 'A', 'English'): 'ENG-9', ('9', 'A', 'Physics'): 'PHY-9'}
PERIODS = [(1, time(8, 0), time(8, 45)), (2, time(8, 45), time(9, 30)), (3, time(9, 30), time(10, 15)),
           (4, time(10, 45), time(11, 30)), (5, time(11, 30), time(12, 15)), (6, time(12, 15), time(13, 0))]
DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']

stats = {k: 0 for k in ['classes', 'subjects', 'assignments', 'students', 'parents', 'slots', 'homework', 'exams',
                        'results', 'attendance']}


def school_days(n):
    d, out = TODAY - timedelta(days=1), []
    while len(out) < n:
        if d.weekday() < 6:  # Mon-Sat
            out.append(d)
        d -= timedelta(days=1)
    return out


@transaction.atomic
def main():
    used_names = set(StudentProfile.objects.values_list('full_name', flat=True))
    cls_subjects = {}
    for (name, section), (ct, subjects) in PLAN.items():
        cls, made = Class.objects.get_or_create(name=name, section=section, academic_year=YEAR,
                                                defaults={'school': school, 'class_teacher': T[ct]})
        stats['classes'] += made
        cls_subjects[cls.id] = []
        for subj_name, tname in subjects.items():
            code = OLD_CODES.get((name, section, subj_name), f'{ABBR[subj_name]}-{name}{section}')
            subj, made = Subject.objects.get_or_create(code=code, defaults={'name': subj_name, 'school': school})
            stats['subjects'] += made
            _, made = TeacherSubjectAssignment.objects.get_or_create(
                teacher=T[tname], subject=subj, assigned_class=cls, academic_year=YEAR)
            stats['assignments'] += made
            cls_subjects[cls.id].append((subj, T[tname]))

        # students (12 per class; 9-A already has its own)
        tag = f'{name}{section}'.lower()
        have = StudentProfile.objects.filter(student_class=cls).count()
        for i in range(1, 13):
            if have >= 10 and (name, section) == ('9', 'A'):
                break
            uname = f's{tag}{i:02d}'
            if User.objects.filter(username=uname).exists():
                continue
            girl = i % 2 == 0
            while True:
                full = f'{rng.choice(GIRLS if girl else BOYS)} {rng.choice(SURNAMES)}'
                if full not in used_names:
                    used_names.add(full)
                    break
            father = f'{rng.choice(FATHERS)} {full.split()[1]}'
            u = User.objects.create_user(username=uname, password='student123', role='student', school=school,
                                         first_name=full.split()[0], last_name=full.split()[1])
            st = StudentProfile.objects.create(
                user=u, school=school, full_name=full, guardian_name=father, gender='F' if girl else 'M',
                date_of_birth=date(2026 - 6 - int(name), rng.randint(1, 12), rng.randint(1, 28)),
                roll_number=f'{name}{section}-{i:02d}', admission_number=f'ADM-{name}{section}-{i:02d}',
                student_class=cls, admission_date=date(2026, 4, 1),
                phone=f'03{rng.randint(0, 4)}{rng.randint(0, 9)}-{rng.randint(1000000, 9999999)}',
                address=f'House {rng.randint(1, 400)}, Block {rng.choice("ABCDEFG")}, Lahore')
            stats['students'] += 1
            pu = User.objects.create_user(username=f'p{tag}{i:02d}', password='parent123', role='parent', school=school,
                                          first_name=father.split()[0], last_name=father.split()[-1])
            par = ParentProfile.objects.create(user=pu, school=school, full_name=father, relation='father',
                                               phone=st.phone)
            par.students.add(st)
            stats['parents'] += 1

    # timetable: no class double-booked in a period, no teacher in two classes at once
    busy = {(s.teacher_id, s.day, s.period_number) for s in TimetableSlot.objects.exclude(teacher=None)}
    taken = {(s.assigned_class_id, s.day, s.period_number) for s in TimetableSlot.objects.all()}
    for di, day in enumerate(DAYS):
        for ci, (cls_id, subjects) in enumerate(cls_subjects.items()):
            for pi, (num, start, end) in enumerate(PERIODS):
                if (cls_id, day, num) in taken:
                    continue
                order = subjects[(di + ci + pi) % len(subjects):] + subjects[:(di + ci + pi) % len(subjects)]
                for subj, teacher in order:
                    if (teacher.id, day, num) not in busy:
                        TimetableSlot.objects.create(assigned_class_id=cls_id, subject=subj, teacher=teacher, day=day,
                                                     period_number=num, start_time=start, end_time=end, duration=45)
                        busy.add((teacher.id, day, num))
                        taken.add((cls_id, day, num))
                        stats['slots'] += 1
                        break

    # homework, exams, results
    tasks = [('Exercise {n} — practice questions', -5, 'Solve all questions of the exercise in your notebook.'),
             ('Chapter {n} summary', 4, 'Write a one-page summary of the chapter and learn the key terms.')]
    exams = [('Monthly Test — October', date(2026, 10, 20), 50, 20),
             ('Mid-Term Examination', date(2026, 11, 16), 100, 40),
             ('Final Term Examination', date(2026, 12, 21), 100, 40)]
    for cls_id, subjects in cls_subjects.items():
        students = list(StudentProfile.objects.filter(student_class_id=cls_id))
        ability = {s.id: rng.uniform(0.45, 0.95) for s in students}
        for subj, teacher in subjects:
            for title, offset, desc in tasks:
                n = rng.randint(2, 9)
                _, made = HomeTask.objects.get_or_create(
                    title=f'{subj.name}: ' + title.format(n=n), assigned_class_id=cls_id, subject=subj,
                    defaults={'description': desc, 'assigned_by': teacher, 'due_date': TODAY + timedelta(days=offset)})
                stats['homework'] += made
            for ename, edate, total, passing in exams:
                ex, made = Exam.objects.get_or_create(
                    subject=subj, assigned_class_id=cls_id, exam_date=edate,
                    defaults={'name': ename, 'created_by': teacher, 'total_marks': total, 'passing_marks': passing})
                stats['exams'] += made
                if edate >= TODAY:
                    continue
                for st in students:
                    pct = min(1.0, max(0.15, rng.gauss(ability[st.id], 0.1)))
                    _, made = Result.objects.get_or_create(
                        student=st, exam=ex,
                        defaults={'marks_obtained': round(total * pct), 'uploaded_by': teacher})
                    stats['results'] += made

    # two weeks of attendance history (today is left alone)
    for cls_id, subjects in cls_subjects.items():
        students = list(StudentProfile.objects.filter(student_class_id=cls_id))
        for d in school_days(12):
            absent_today = {s.id for s in students if rng.random() < 0.07}
            leave_today = {s.id for s in students if rng.random() < 0.03} - absent_today
            for subj, teacher in subjects:
                for st in students:
                    status = 'absent' if st.id in absent_today else ('leave' if st.id in leave_today else 'present')
                    _, made = Attendance.objects.get_or_create(
                        student=st, subject=subj, date=d,
                        defaults={'student_class_id': cls_id, 'marked_by': teacher, 'status': status, 'source': 'manual'})
                    stats['attendance'] += made


if __name__ == '__main__':
    main()
    print('Added:', ', '.join(f'{k} {v}' for k, v in stats.items()))
    for cls in Class.objects.order_by('name', 'section'):
        print(f'  {cls}: {StudentProfile.objects.filter(student_class=cls).count()} students, '
              f'class teacher {cls.class_teacher.user.username if cls.class_teacher else "-"}')
