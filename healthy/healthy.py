"""
[개발4팀 바람길] 헬스케어 관제 대시보드 코어 서버 (healthy.py)
- 포트: 5005 (전사 5호 공식 서비스)
- 프레임워크: Flask + Jinja2 + Chart.js
- 데이터베이스: 전사 표준 db_config.py 연동 (MySQL 'healthy' 및 SQLite 'healthy.db' 완벽 호환)
- 운영 모드: Read-Only 초경량 고속 렌더링 관제 시스템
"""

import json
import os
from datetime import datetime, date, timedelta
from pathlib import Path
from flask import Flask, render_template, jsonify, request, send_from_directory

from db_config import get_db, DB_TYPE

_BASE_DIR = Path(__file__).resolve().parent

app = Flask(
    __name__,
    template_folder=str(_BASE_DIR / "templates"),
    static_folder=str(_BASE_DIR / "static"),
)
app.config["JSON_AS_ASCII"] = False


@app.after_request
def add_no_cache_headers(response):
    """API 및 대시보드 뷰에 브라우저 캐시 방지 헤더 적용 (DB 실시간 반영 보장)"""
    if request.path.startswith("/api/") or request.path in ("/", "/squat"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


def _next_quarterly_exam(latest_exam_val) -> date:
    """최신 피검사 일자 기준 13주(91일) 후 차기 정기검진 예정일 산출 (2026-11-17 ➔ 2027-02-16 화)"""
    if not latest_exam_val:
        return date(2027, 2, 16)
    if isinstance(latest_exam_val, str):
        ed = datetime.strptime(latest_exam_val[:10], "%Y-%m-%d").date()
    elif isinstance(latest_exam_val, datetime):
        ed = latest_exam_val.date()
    else:
        ed = latest_exam_val
    return ed + timedelta(days=91)


def _get_max_workout_date(db) -> date:
    """최신 운동 기록 일자를 date 객체로 반환"""
    cur = db.execute("SELECT MAX(workout_date) FROM workouts")
    row = cur.fetchone()
    val = row[0] if row else None
    if isinstance(val, str):
        return datetime.strptime(val, "%Y-%m-%d").date()
    elif isinstance(val, (datetime, date)):
        return val if isinstance(val, date) else val.date()
    return date.today()


@app.route("/")
def index():
    """메인 대시보드 뷰"""
    return render_template("index.html")


@app.route("/squat")
def squat_guide():
    """모바일 운동용 스쿼트 호흡·템포 가이드 뷰"""
    return render_template("squat.html")


@app.route("/manifest.json")
def manifest():
    """PWA 매니페스트"""
    return send_from_directory(str(_BASE_DIR / "static"), "manifest.json")


@app.route("/api/summary")
def api_summary():
    """상단 핵심 KPI 요약 카드 데이터"""
    with get_db() as db:
        # 1. 최근 체성분
        cur = db.execute(
            """
            SELECT measure_date, weight_kg, skeletal_muscle_kg, body_fat_pct, bmi, is_dehydrated, notes
            FROM body_composition
            ORDER BY measure_date DESC
            LIMIT 1
            """
        )
        latest_body = cur.fetchone()

        # 직전 체성분 (변화량 계산)
        cur = db.execute(
            """
            SELECT weight_kg, skeletal_muscle_kg, body_fat_pct
            FROM body_composition
            ORDER BY measure_date DESC
            LIMIT 1 OFFSET 1
            """
        )
        prev_body = cur.fetchone()

        # 2. 최근 7일 운동 통계 (MySQL/SQLite 공통 파라미터 바인딩)
        max_d = _get_max_workout_date(db)
        cutoff_7d = (max_d - timedelta(days=6)).strftime("%Y-%m-%d")

        cur = db.execute(
            """
            SELECT 
                COUNT(DISTINCT w.workout_date) AS active_days,
                COUNT(s.id) AS session_count,
                COALESCE(SUM(s.distance_km), 0) AS total_distance,
                COALESCE(SUM(s.total_kcal), 0) AS total_kcal,
                COALESCE(SUM(s.active_kcal), 0) AS active_kcal,
                COALESCE(SUM(s.duration_seconds), 0) AS total_duration_seconds
            FROM workouts w
            JOIN workout_sessions s ON w.id = s.workout_id
            WHERE w.workout_date >= ?
            """,
            (cutoff_7d,),
        )
        week_stats = cur.fetchone()

        # 3. 전체 누적 운동 통계
        cur = db.execute(
            """
            SELECT 
                COUNT(DISTINCT w.workout_date) AS total_days,
                COUNT(s.id) AS total_sessions,
                COALESCE(SUM(s.distance_km), 0) AS total_distance,
                COALESCE(SUM(s.total_kcal), 0) AS total_kcal,
                MIN(w.workout_date) AS start_date,
                MAX(w.workout_date) AS end_date
            FROM workouts w
            JOIN workout_sessions s ON w.id = s.workout_id
            """
        )
        total_stats = cur.fetchone()

        # 4. 최신 혈액검사 KPI 및 차기 분기 피검사 D-Day 동적 계산 (+3개월)
        cur = db.execute(
            """
            SELECT exam_date, hba1c_pct, triglyceride_mgdl, uric_acid_mgdl, ldl_mgdl, fasting_glucose
            FROM clinical_lab_results
            ORDER BY exam_date DESC
            LIMIT 1
            """
        )
        latest_clinical = cur.fetchone()

        target_exam_date = _next_quarterly_exam(latest_clinical[0] if latest_clinical else None)
        d_day = (target_exam_date - date.today()).days

        # 5. 최신 공복혈당 (일상 자가 측정 vs 병원 정기검진 중 가장 최신 일자 기준)
        cur = db.execute(
            """
            SELECT workout_date, morning_fasting_blood_sugar
            FROM workouts
            WHERE morning_fasting_blood_sugar IS NOT NULL
            ORDER BY workout_date DESC
            LIMIT 1
            """
        )
        latest_fbs_row = cur.fetchone()
        self_date = str(latest_fbs_row[0])[:10] if latest_fbs_row else ""
        clin_date = str(latest_clinical[0])[:10] if latest_clinical and latest_clinical[5] is not None else ""

        if clin_date and clin_date >= self_date:
            latest_fbs = {
                "date": clin_date,
                "glucose": int(latest_clinical[5]),
                "source": "검진",
            }
        elif latest_fbs_row:
            latest_fbs = {
                "date": self_date,
                "glucose": int(latest_fbs_row[1]),
                "source": "측정",
            }
        else:
            latest_fbs = None

        muscle_delta = (
            round(float(latest_body[2]) - float(prev_body[1]), 2)
            if (latest_body and prev_body and latest_body[2] and prev_body[1])
            else 0.0
        )
        weight_delta = (
            round(float(latest_body[1]) - float(prev_body[0]), 2)
            if (latest_body and prev_body and latest_body[1] and prev_body[0])
            else 0.0
        )

        w_kg = float(latest_body[1]) if latest_body and latest_body[1] else 0.0
        m_kg = float(latest_body[2]) if latest_body and latest_body[2] else 0.0
        muscle_pct = round((m_kg / w_kg) * 100, 1) if w_kg > 0 else 0.0
        if m_kg >= 35.0:
            muscle_status_text = f"사수 완료 (근육율 {muscle_pct}%)"
            is_muscle_ok = True
        elif muscle_pct >= 42.0:
            muscle_status_text = f"린매스 양호 (근육율 {muscle_pct}%)"
            is_muscle_ok = True
        else:
            muscle_status_text = "관리 요망"
            is_muscle_ok = False

        return jsonify({
            "status": "success",
            "db_engine": DB_TYPE,
            "fasting_blood_sugar": latest_fbs,
            "body": {
                "date": str(latest_body[0]) if latest_body else None,
                "weight_kg": w_kg,
                "skeletal_muscle_kg": m_kg,
                "body_fat_pct": float(latest_body[3]) if latest_body else 0,
                "body_fat_kg": round(w_kg * (float(latest_body[3]) / 100.0), 2) if latest_body and w_kg and latest_body[3] else 0.0,
                "bmi": float(latest_body[4]) if latest_body else 0,
                "muscle_line_status": muscle_status_text,
                "is_muscle_ok": is_muscle_ok,
                "muscle_pct": muscle_pct,
                "muscle_delta": muscle_delta,
                "weight_delta": weight_delta,
                "notes": latest_body[6] if latest_body else "",
            },
            "week": {
                "active_days": int(week_stats[0]) if week_stats else 0,
                "session_count": int(week_stats[1]) if week_stats else 0,
                "distance_km": round(float(week_stats[2]), 2) if week_stats else 0,
                "total_kcal": int(week_stats[3]) if week_stats else 0,
                "active_kcal": int(week_stats[4]) if week_stats else 0,
                "duration_minutes": round(float(week_stats[5] or 0) / 60, 1) if week_stats else 0,
            },
            "total": {
                "days": int(total_stats[0]) if total_stats else 0,
                "sessions": int(total_stats[1]) if total_stats else 0,
                "distance_km": round(float(total_stats[2]), 2) if total_stats else 0,
                "total_kcal": int(total_stats[3]) if total_stats else 0,
                "period": f"{str(total_stats[4])[:10]} ~ {str(total_stats[5])[:10]}" if total_stats else "",
            },
            "clinical": {
                "exam_date": str(latest_clinical[0]) if latest_clinical else "",
                "hba1c": float(latest_clinical[1]) if latest_clinical and latest_clinical[1] is not None else 0,
                "tg": int(latest_clinical[2]) if latest_clinical and latest_clinical[2] is not None else 0,
                "uric_acid": float(latest_clinical[3]) if latest_clinical and latest_clinical[3] is not None else 0,
                "ldl": int(latest_clinical[4]) if latest_clinical and latest_clinical[4] is not None else 0,
                "glucose": int(latest_clinical[5]) if latest_clinical and latest_clinical[5] is not None else 0,
                "d_day": d_day,
                "target_date": target_exam_date.strftime("%Y-%m-%d"),
            },
        })


@app.route("/api/chart/body-comp")
def api_chart_body_comp():
    """체성분 시계열 차트 데이터 (체중 vs 골격근량 듀얼 축)"""
    with get_db() as db:
        cur = db.execute(
            """
            SELECT measure_date, weight_kg, skeletal_muscle_kg, body_fat_pct, bmi, is_dehydrated, notes
            FROM body_composition
            ORDER BY measure_date ASC
            """
        )
        rows = cur.fetchall()

        labels = [str(r[0]) for r in rows]
        weights = [float(r[1]) for r in rows]
        muscles = [float(r[2]) for r in rows]
        fat_pcts = [float(r[3]) for r in rows]
        fat_masses = [round(w * (f / 100.0), 2) for w, f in zip(weights, fat_pcts)]
        bmis = [float(r[4]) for r in rows]
        target_muscle_line = [35.0 for _ in rows]

        return jsonify({
            "status": "success",
            "labels": labels,
            "weights": weights,
            "muscles": muscles,
            "fat_pcts": fat_pcts,
            "fat_masses": fat_masses,
            "bmis": bmis,
            "target_muscle_line": target_muscle_line,
        })


@app.route("/api/chart/workouts")
def api_chart_workouts():
    """
    운동 시계열 차트 및 필터링 데이터
    - days: 7, 30, all
    - sport: all, cycling, walking
    """
    days = request.args.get("days", "all")
    sport = request.args.get("sport", "all").lower()

    with get_db() as db:
        max_d = _get_max_workout_date(db)
        params = []

        date_filter = ""
        if days == "7":
            cutoff = (max_d - timedelta(days=6)).strftime("%Y-%m-%d")
            date_filter = "AND w.workout_date >= ?"
            params.append(cutoff)
        elif days == "30":
            cutoff = (max_d - timedelta(days=29)).strftime("%Y-%m-%d")
            date_filter = "AND w.workout_date >= ?"
            params.append(cutoff)

        sport_filter = ""
        if sport in ("cycling", "자전거"):
            sport_filter = "AND (s.sport_type LIKE '%자전거%' OR s.sport_type LIKE '%Cycling%')"
        elif sport in ("walking", "걷기"):
            sport_filter = "AND (s.sport_type LIKE '%걷기%' OR s.sport_type LIKE '%Walking%')"

        query = f"""
            SELECT 
                w.workout_date,
                w.day_of_week,
                w.evaluation,
                w.morning_fasting_blood_sugar,
                COALESCE(SUM(s.distance_km), 0) AS total_distance,
                COALESCE(SUM(s.total_kcal), 0) AS total_kcal,
                COALESCE(SUM(s.active_kcal), 0) AS active_kcal,
                COALESCE(SUM(s.duration_seconds), 0) AS total_duration,
                COALESCE(AVG(s.avg_heart_rate_bpm), 0) AS avg_hr,
                COALESCE(MAX(s.max_heart_rate_bpm), 0) AS max_hr,
                COUNT(s.id) AS session_count
            FROM workouts w
            JOIN workout_sessions s ON w.id = s.workout_id
            WHERE 1=1 {date_filter} {sport_filter}
            GROUP BY w.workout_date, w.day_of_week, w.evaluation, w.morning_fasting_blood_sugar
            ORDER BY w.workout_date ASC
        """
        cur = db.execute(query, tuple(params) if params else None)
        rows = cur.fetchall()

        labels = [f"{str(r[0])} ({r[1]})" for r in rows]
        dates = [str(r[0]) for r in rows]
        distances = [round(float(r[4]), 2) for r in rows]
        total_kcals = [int(r[5]) for r in rows]
        active_kcals = [int(r[6]) for r in rows]
        durations_min = [round(int(r[7]) / 60, 1) for r in rows]
        avg_hrs = [int(round(float(r[8]))) for r in rows]
        evaluations = [r[2] for r in rows]
        fbs_list = [r[3] for r in rows]

        return jsonify({
            "status": "success",
            "labels": labels,
            "dates": dates,
            "distances": distances,
            "total_kcals": total_kcals,
            "active_kcals": active_kcals,
            "durations_min": durations_min,
            "avg_hrs": avg_hrs,
            "evaluations": evaluations,
            "fasting_blood_sugars": fbs_list,
        })


@app.route("/api/chart/clinical")
def api_chart_clinical():
    """정기 피검사 목표 대비 시계열 데이터"""
    with get_db() as db:
        cur = db.execute(
            """
            SELECT 
                exam_date, hba1c_pct, fasting_glucose, triglyceride_mgdl,
                ldl_mgdl, uric_acid_mgdl, ast_u_l, alt_u_l, creatinine_mgdl, notes
            FROM clinical_lab_results
            ORDER BY exam_date ASC
            """
        )
        rows = cur.fetchall()

        labels = [str(r[0]) for r in rows]
        hba1c = [float(r[1]) if r[1] is not None else None for r in rows]
        glucose = [int(r[2]) if r[2] is not None else None for r in rows]
        tg = [int(r[3]) if r[3] is not None else None for r in rows]
        ldl = [int(r[4]) if r[4] is not None else None for r in rows]
        uric_acid = [float(r[5]) if r[5] is not None else None for r in rows]
        ast = [int(r[6]) if r[6] is not None else None for r in rows]
        alt = [int(r[7]) if r[7] is not None else None for r in rows]
        creatinine = [float(r[8]) if r[8] is not None else None for r in rows]
        notes = [r[9] for r in rows]

        return jsonify({
            "status": "success",
            "labels": labels,
            "hba1c": hba1c,
            "glucose": glucose,
            "tg": tg,
            "ldl": ldl,
            "uric_acid": uric_acid,
            "ast": ast,
            "alt": alt,
            "creatinine": creatinine,
            "notes": notes,
            # 목표선
            "targets": {
                "hba1c": 5.5,
                "glucose": 95,
                "tg": 120,
                "ldl_low": 70,
                "ldl_high": 80,
                "uric_acid": 6.50,
                "creatinine_max": 1.10,
            },
        })


@app.route("/api/workouts")
def api_workouts():
    """일자별 운동 일지 전체 목록 (세션 및 스플릿 포함)"""
    days = request.args.get("days", "all")
    sport = request.args.get("sport", "all").lower()

    with get_db() as db:
        max_d = _get_max_workout_date(db)
        params = []

        date_filter = ""
        if days == "7":
            cutoff = (max_d - timedelta(days=6)).strftime("%Y-%m-%d")
            date_filter = "AND w.workout_date >= ?"
            params.append(cutoff)
        elif days == "30":
            cutoff = (max_d - timedelta(days=29)).strftime("%Y-%m-%d")
            date_filter = "AND w.workout_date >= ?"
            params.append(cutoff)

        sport_filter = ""
        if sport in ("cycling", "자전거"):
            sport_filter = "AND (s.sport_type LIKE '%자전거%' OR s.sport_type LIKE '%Cycling%')"
        elif sport in ("walking", "걷기"):
            sport_filter = "AND (s.sport_type LIKE '%걷기%' OR s.sport_type LIKE '%Walking%')"

        # 물 섭취 달성 날짜 사전 조회
        _ensure_water_table(db)
        w_intake_rows = db.execute("SELECT intake_date FROM water_intake WHERE is_achieved = 1").fetchall()
        water_done_set = {str(r[0])[:10] for r in w_intake_rows}

        # 스쿼트 & 카프레이즈 완료 기록 사전 조회 (날짜별 분리 집계)
        squat_map, calf_map = _get_home_exercise_maps(db)

        # 1. 일자별 운동 마스터
        w_cur = db.execute(
            f"""
            SELECT DISTINCT
                w.id, w.workout_date, w.day_of_week, w.time_of_day,
                w.workout_type, w.routine_name, w.morning_fasting_blood_sugar,
                w.evaluation, w.notes
            FROM workouts w
            LEFT JOIN workout_sessions s ON w.id = s.workout_id
            WHERE 1=1 {date_filter} {sport_filter}
            ORDER BY w.workout_date DESC
            """,
            tuple(params) if params else None,
        )
        workouts = []
        for w_row in w_cur.fetchall():
            w_id = w_row[0]
            w_date_str = str(w_row[1])

            # 해당 일자 체성분 확인
            b_cur = db.execute(
                "SELECT weight_kg, skeletal_muscle_kg, body_fat_pct, bmi, notes FROM body_composition WHERE measure_date = ?",
                (w_date_str,),
            )
            b_row = b_cur.fetchone()

            # 해당 일자 세션 목록
            s_cur = db.execute(
                f"""
                SELECT 
                    id, session_no, sport_type, session_name,
                    duration_seconds, duration_str, distance_km, estimated_distance_km,
                    active_kcal, total_kcal, elevation_gain_m,
                    avg_heart_rate_bpm, max_heart_rate_bpm, avg_speed_kmh,
                    avg_pace, effort, weather_info, notes
                FROM workout_sessions
                WHERE workout_id = ? {sport_filter.replace('s.', '')}
                ORDER BY session_no ASC
                """,
                (w_id,),
            )
            sessions = []
            for s_row in s_cur.fetchall():
                sess_id = s_row[0]
                sp_cur = db.execute(
                    """
                    SELECT split_no, distance_km, time_str, speed_kmh, heart_rate_bpm
                    FROM session_splits
                    WHERE session_id = ?
                    ORDER BY split_no ASC
                    """,
                    (sess_id,),
                )
                splits = [
                    {
                        "split_no": sp[0],
                        "distance_km": float(sp[1]) if sp[1] is not None else None,
                        "time_str": sp[2],
                        "speed_kmh": float(sp[3]) if sp[3] is not None else None,
                        "heart_rate_bpm": sp[4],
                    }
                    for sp in sp_cur.fetchall()
                ]

                weather_parsed = None
                if s_row[16]:
                    try:
                        weather_parsed = json.loads(s_row[16])
                    except Exception:
                        pass

                sessions.append({
                    "id": s_row[0],
                    "session_no": s_row[1],
                    "sport_type": s_row[2],
                    "name": s_row[3],
                    "duration_seconds": int(s_row[4] or 0),
                    "duration_str": s_row[5],
                    "distance_km": float(s_row[6] or 0),
                    "estimated_distance_km": float(s_row[7]) if s_row[7] else None,
                    "active_kcal": int(s_row[8] or 0),
                    "total_kcal": int(s_row[9] or 0),
                    "elevation_gain_m": int(s_row[10] or 0),
                    "avg_heart_rate_bpm": s_row[11],
                    "max_heart_rate_bpm": s_row[12],
                    "avg_speed_kmh": float(s_row[13]) if s_row[13] is not None else None,
                    "avg_pace": s_row[14],
                    "effort": s_row[15],
                    "weather": weather_parsed,
                    "notes": s_row[17],
                    "splits": splits,
                })

            total_dist = sum(s["distance_km"] for s in sessions)
            total_kcal = sum(s["total_kcal"] for s in sessions)
            total_active_kcal = sum(s["active_kcal"] for s in sessions)
            total_duration_sec = sum(s["duration_seconds"] for s in sessions)

            workouts.append({
                "id": w_row[0],
                "date": w_date_str,
                "day_of_week": w_row[2],
                "time_of_day": w_row[3],
                "workout_type": w_row[4],
                "routine_name": w_row[5],
                "fasting_blood_sugar": w_row[6],
                "water_achieved": w_date_str[:10] in water_done_set,
                "squat": squat_map.get(w_date_str[:10]),
                "calf": calf_map.get(w_date_str[:10]),
                "evaluation": w_row[7],
                "notes": w_row[8],
                "body_comp": {
                    "weight_kg": float(b_row[0]),
                    "skeletal_muscle_kg": float(b_row[1]),
                    "body_fat_pct": float(b_row[2]),
                    "bmi": float(b_row[3]),
                    "notes": b_row[4],
                } if b_row else None,
                "summary": {
                    "total_distance_km": round(total_dist, 2),
                    "total_kcal": total_kcal,
                    "total_active_kcal": total_active_kcal,
                    "total_duration_str": f"{total_duration_sec // 3600}:{(total_duration_sec % 3600) // 60:02d}:{total_duration_sec % 60:02d}",
                    "session_count": len(sessions),
                },
                "sessions": sessions,
            })

        # 유산소 기록이 없는 날에 스쿼트/카프레이즈만 완료한 경우 단독 카드 추가 (전체 종목 필터 기준)
        if sport == "all":
            existing_dates = {str(w["date"])[:10] for w in workouts}
            cutoff_str = params[0] if params else None
            dow_names = ["월", "화", "수", "목", "금", "토", "일"]
            home_dates = sorted(set(squat_map.keys()) | set(calf_map.keys()), reverse=True)
            for h_date in home_dates:
                if h_date in existing_dates:
                    continue
                if cutoff_str and h_date < cutoff_str:
                    continue
                sq_info = squat_map.get(h_date)
                cf_info = calf_map.get(h_date)
                try:
                    d_obj = datetime.strptime(h_date, "%Y-%m-%d").date()
                    dow_kor = dow_names[d_obj.weekday()]
                except Exception:
                    dow_kor = ""
                dur_sec = int((sq_info["duration_seconds"] if sq_info else 0) + (cf_info["duration_seconds"] if cf_info else 0))
                dur_str = f"{dur_sec // 3600}:{(dur_sec % 3600) // 60:02d}:{dur_sec % 60:02d}"
                parts = []
                notes_parts = []
                if sq_info:
                    parts.append(f"스쿼트 {sq_info['label']}")
                    notes_parts.append(f"스쿼트 {sq_info['total_sets']}세트/{sq_info['total_reps']}회")
                if cf_info:
                    parts.append(f"카프레이즈 {cf_info['label']}")
                    notes_parts.append(f"카프레이즈 {cf_info['total_sets']}세트/{cf_info['total_reps']}회")
                workouts.append({
                    "id": f"home-{h_date}",
                    "date": h_date,
                    "day_of_week": dow_kor,
                    "time_of_day": "",
                    "workout_type": "하체 근력 (홈트)",
                    "routine_name": " · ".join(parts),
                    "fasting_blood_sugar": None,
                    "water_achieved": h_date in water_done_set,
                    "squat": sq_info,
                    "calf": cf_info,
                    "evaluation": "적정 (근력 완료)",
                    "notes": "바람길 홈트 가이드 완료 · " + " / ".join(notes_parts),
                    "body_comp": None,
                    "summary": {
                        "total_distance_km": 0,
                        "total_kcal": 0,
                        "total_active_kcal": 0,
                        "total_duration_str": dur_str,
                        "session_count": 0,
                    },
                    "sessions": [],
                })
            workouts.sort(key=lambda item: str(item["date"]), reverse=True)

        return jsonify({"status": "success", "count": len(workouts), "workouts": workouts})


@app.route("/api/clinical/items")
def api_clinical_items():
    """피검사 전 항목 비교 원천 데이터 (DB 동적 일자 조회)"""
    with get_db() as db:
        cur_dates = db.execute(
            "SELECT DISTINCT exam_date FROM clinical_lab_items ORDER BY exam_date ASC"
        )
        dates = [str(r[0])[:10] for r in cur_dates.fetchall()]

        cur = db.execute(
            """
            SELECT exam_date, category, item_name, result_value, numeric_value, reference_range, unit, evaluation
            FROM clinical_lab_items
            ORDER BY id ASC
            """
        )
        rows = cur.fetchall()

        items_map = {}

        for r in rows:
            ed = str(r[0])[:10]
            cat, name, r_val, n_val, ref, unit, eval_text = (
                r[1], r[2], r[3], r[4], r[5], r[6], r[7]
            )
            key = (cat, name)
            if key not in items_map:
                items_map[key] = {
                    "category": cat,
                    "name": name,
                    "reference": ref,
                    "unit": unit,
                    "evaluation": eval_text,
                    "values": {},
                }
            items_map[key]["values"][ed] = r_val

        return jsonify({
            "status": "success",
            "dates": dates,
            "items": list(items_map.values()),
        })


# 주간 운동 계획 (동절기 걷기 중심 주간 배분 — 자전거·하체 근력 제외) — 요일(0=월) → 계획 항목
# kind: walking(걷기) / any(종목 무관) / rest(휴식)
WEEKLY_PLAN = {
    0: {"title": "평지 걷기 (모닝 산책)", "items": [("walking", 40, "평지 걷기 50~60분", False)]},
    1: {"title": "평지 걷기 (집중 워킹)", "items": [("walking", 40, "평지 걷기 50~60분", False)]},
    2: {"title": "언덕 걷기 (1회차)", "items": [("walking", 40, "언덕 걷기 70분 이내", False)]},
    3: {"title": "평지 걷기 (리커버리)", "items": [("walking", 40, "평지 걷기 50~60분", False)]},
    4: {"title": "평지 걷기 (주간 피니시)", "items": [("walking", 40, "평지 걷기 50~60분", False)]},
    5: {"title": "완전 휴식 (또는 스트레칭)", "items": [("rest", 0, "완전 휴식", True)]},
    6: {"title": "완전 휴식 (또는 언덕 걷기 2회차)", "items": [("rest", 0, "완전 휴식", True)]},
}
WEEKLY_LIMITS = {"hill_max": 2, "long_max": 1, "rest_min": 2}
PLAN_START = date(2026, 10, 19)  # 개정 주간 배분 시행일(월). 이전 주는 소급 평가하지 않음
HILL_ELEVATION_M = 100
LONG_DAY_MIN = 120


def _sport_kind(sport_type: str) -> str:
    s = (sport_type or "").lower()
    if "자전거" in s or "cycling" in s:
        return "cycling"
    if "걷기" in s or "walking" in s or "walk" in s:
        return "walking"
    return "other"


@app.route("/api/weekly-plan")
def api_weekly_plan():
    """주간(월~일) 진행 현황과 남은 계획, 주간 가이드라인 준수 현황 (offset 지원)"""
    today = date.today()
    week_offset = min(0, request.args.get("offset", default=0, type=int))
    monday = (today - timedelta(days=today.weekday())) + timedelta(weeks=week_offset)
    sunday = monday + timedelta(days=6)

    with get_db() as db:
        cur = db.execute(
            """
            SELECT w.workout_date, s.sport_type, s.duration_seconds, s.elevation_gain_m, s.total_kcal
            FROM workouts w
            JOIN workout_sessions s ON w.id = s.workout_id
            WHERE w.workout_date >= ? AND w.workout_date <= ?
            """,
            (monday.strftime("%Y-%m-%d"), sunday.strftime("%Y-%m-%d")),
        )
        rows = cur.fetchall()

        _ensure_water_table(db)
        water_rows = db.execute(
            "SELECT intake_date, is_achieved FROM water_intake WHERE intake_date >= ? AND intake_date <= ?",
            (monday.strftime("%Y-%m-%d"), sunday.strftime("%Y-%m-%d")),
        ).fetchall()
        squat_map, calf_map = _get_home_exercise_maps(db, monday.strftime("%Y-%m-%d"), sunday.strftime("%Y-%m-%d"))
    water_map = {str(r[0])[:10]: bool(r[1]) for r in water_rows}

    agg = {}
    for r in rows:
        d = str(r[0])[:10]
        a = agg.setdefault(d, {"cycling": 0, "walking": 0, "other": 0,
                               "walk_elev": 0, "minutes": 0, "kcal": 0})
        kind = _sport_kind(r[1])
        mins = (r[2] or 0) / 60
        a[kind] += mins
        a["minutes"] += mins
        a["kcal"] += r[4] or 0
        if kind == "walking":
            a["walk_elev"] += r[3] or 0

    pre_plan = monday < PLAN_START
    days, hill_days, long_days, rest_days = [], 0, 0, 0
    total_min = total_kcal = 0
    water_count = 0
    next_up = None
    for i in range(7):
        d = monday + timedelta(days=i)
        ds = d.strftime("%Y-%m-%d")
        a = agg.get(ds)
        plan = WEEKLY_PLAN[i]
        is_past, is_today = d < today, d == today
        w_done = water_map.get(ds, False)
        if w_done:
            water_count += 1
        items = []
        for kind, need, label, optional in plan["items"]:
            label_out = label
            if kind == "rest":
                done = a is None
                if (is_past or is_today) and a is None:
                    status = "rest"
                elif (is_past or is_today) and a is not None and optional:
                    status = "done"
                    label_out = "언덕/산책 완료"
                else:
                    status = "pending"
            elif kind == "any":
                done = bool(a) and a["minutes"] >= need
                status = "done" if done else ("legacy" if pre_plan and is_past else ("skipped" if is_past and optional else ("missed" if is_past else ("today" if is_today else "pending"))))
            else:
                done = bool(a) and a[kind] >= need
                if done:
                    status = "done"
                elif is_past:
                    status = "legacy" if pre_plan else ("skipped" if optional else "missed")
                else:
                    status = "today" if is_today else "pending"
            items.append({"kind": kind, "label": label_out, "optional": optional, "status": status})
            if status in ("pending", "today") and kind != "rest" and not optional and next_up is None:
                next_up = {"date": ds, "label": f"{'오늘' if is_today else ds[5:]} {label_out}"}
        if a:
            total_min += a["minutes"]
            total_kcal += a["kcal"]
            if a["walk_elev"] >= HILL_ELEVATION_M:
                hill_days += 1
            if a["minutes"] > LONG_DAY_MIN:
                long_days += 1
        elif is_past or is_today:
            rest_days += 1
        days.append({
            "date": ds, "dow": ["월", "화", "수", "목", "금", "토", "일"][i],
            "is_today": is_today, "is_past": is_past, "title": plan["title"],
            "items": items,
            "water_achieved": w_done,
            "squat": squat_map.get(ds),
            "calf": calf_map.get(ds),
            "actual": None if not a else {
                "minutes": round(a["minutes"]), "kcal": round(a["kcal"]),
                "elevation_m": round(a["walk_elev"]),
            },
        })

    L = WEEKLY_LIMITS
    elapsed_days = min(7, max(1, (today - monday).days + 1))
    guards = [
        {"key": "hill", "label": "언덕 걷기(고도 100m↑)", "value": hill_days, "target": f"주 {L['hill_max']}회 이하",
         "ok": hill_days <= L["hill_max"]},
        {"key": "long", "label": "120분 초과일", "value": long_days, "target": f"주 {L['long_max']}회 이하",
         "ok": long_days <= L["long_max"]},
        {"key": "rest", "label": "휴식일(누적 기준)", "value": rest_days, "target": f"주 {L['rest_min']}일 권장",
         "ok": rest_days >= L["rest_min"] or today < sunday},
        {"key": "water", "label": "💧 물 2L+ 섭취", "value": water_count, "target": "매일 2L+ (요산 배출)",
         "ok": water_count >= elapsed_days or (week_offset == 0 and water_map.get(today.strftime("%Y-%m-%d"), False))},
    ]
    return jsonify({
        "status": "success",
        "week_offset": week_offset,
        "can_next": week_offset < 0,
        "week_start": monday.strftime("%Y-%m-%d"), "week_end": sunday.strftime("%Y-%m-%d"),
        "days": days, "guards": guards, "next_up": next_up,
        "pre_plan": pre_plan, "plan_start": PLAN_START.strftime("%Y-%m-%d"),
        "next_week": [{"dow": ["월", "화", "수", "목", "금", "토", "일"][i], "title": WEEKLY_PLAN[i]["title"]}
                      for i in range(7)] if pre_plan else None,
        "total_minutes": round(total_min), "total_kcal": round(total_kcal),
    })


def _ensure_water_table(db):
    """water_intake 테이블 존재 보장"""
    if DB_TYPE == "mysql":
        db.execute("""
            CREATE TABLE IF NOT EXISTS water_intake (
                id INT AUTO_INCREMENT PRIMARY KEY,
                intake_date DATE NOT NULL UNIQUE,
                is_achieved INT DEFAULT 1,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """)
    else:
        db.execute("""
            CREATE TABLE IF NOT EXISTS water_intake (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                intake_date DATE NOT NULL UNIQUE,
                is_achieved INTEGER DEFAULT 1,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)


def _sync_water_json(db):
    """water_intake 테이블 이력을 water_logs.json으로 동기화 (마이그레이션 시 유실 방지)"""
    rows = db.execute("SELECT intake_date, is_achieved, updated_at FROM water_intake ORDER BY intake_date ASC").fetchall()
    payload = {
        str(r[0])[:10]: {
            "is_achieved": int(r[1]),
            "updated_at": str(r[2] or ""),
        }
        for r in rows
    }
    workspace_dir = _BASE_DIR.parent.parent
    for folder in [_BASE_DIR, workspace_dir / "cowork" / "healthy", workspace_dir / "utils" / "healthy"]:
        if folder.exists():
            try:
                with open(folder / "water_logs.json", "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=2)
            except Exception:
                pass


def _build_water_summary(db) -> dict:
    """물 2L+ 섭취 현황 및 연속 일수 계산"""
    _ensure_water_table(db)
    today = date.today()
    today_str = today.strftime("%Y-%m-%d")
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)

    rows = db.execute(
        "SELECT intake_date, is_achieved FROM water_intake WHERE is_achieved = 1 ORDER BY intake_date DESC"
    ).fetchall()
    achieved_dates = {str(r[0])[:10] for r in rows}

    # 연속 달성 일수 계산 (오늘 달성 시 오늘부터, 미달성 시 어제부터 역산)
    streak = 0
    cursor_d = today if today_str in achieved_dates else (today - timedelta(days=1))
    while cursor_d.strftime("%Y-%m-%d") in achieved_dates:
        streak += 1
        cursor_d -= timedelta(days=1)

    week_count = sum(
        1 for d_str in achieved_dates
        if monday.strftime("%Y-%m-%d") <= d_str <= sunday.strftime("%Y-%m-%d")
    )

    return {
        "status": "success",
        "today_date": today_str,
        "today_achieved": today_str in achieved_dates,
        "streak": streak,
        "week_count": week_count,
        "total_days": len(achieved_dates),
    }


@app.route("/api/water", methods=["GET"])
def api_water_status():
    """물 2L+ 섭취 상태 조회"""
    with get_db() as db:
        return jsonify(_build_water_summary(db))


@app.route("/api/water/toggle", methods=["POST"])
def api_water_toggle():
    """특정 일자(기본 오늘) 물 2L+ 마시기 원클릭 토글"""
    body = request.get_json(silent=True) or {}
    target_str = str(body.get("date") or date.today().strftime("%Y-%m-%d"))[:10]
    try:
        datetime.strptime(target_str, "%Y-%m-%d")
    except ValueError:
        return jsonify({"status": "error", "message": "Invalid date format"}), 400

    with get_db() as db:
        _ensure_water_table(db)
        row = db.execute("SELECT is_achieved FROM water_intake WHERE intake_date = ?", (target_str,)).fetchone()
        if "achieved" in body:
            new_val = 1 if body["achieved"] else 0
        else:
            new_val = 0 if (row and int(row[0]) == 1) else 1

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if row:
            db.execute(
                "UPDATE water_intake SET is_achieved = ?, updated_at = ? WHERE intake_date = ?",
                (new_val, now_str, target_str),
            )
        else:
            db.execute(
                "INSERT INTO water_intake (intake_date, is_achieved, updated_at) VALUES (?, ?, ?)",
                (target_str, new_val, now_str),
            )
        db.commit()
        _sync_water_json(db)

        res = _build_water_summary(db)
        res["toggled_date"] = target_str
        res["toggled_achieved"] = bool(new_val)
        return jsonify(res)


# ============================================================================
# Squat Logs (스쿼트 가이드 완료 기록 DB + JSON 미러링)
# ============================================================================

def _ensure_squat_table(db):
    """squat_logs 테이블 존재 보장"""
    if DB_TYPE == "mysql":
        db.execute("""
            CREATE TABLE IF NOT EXISTS squat_logs (
                id INT AUTO_INCREMENT PRIMARY KEY,
                log_date DATE NOT NULL,
                mode VARCHAR(32) DEFAULT 'pulse',
                sets INT DEFAULT 6,
                reps INT DEFAULT 6,
                total_reps INT DEFAULT 36,
                duration_seconds INT DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """)
    else:
        db.execute("""
            CREATE TABLE IF NOT EXISTS squat_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                log_date DATE NOT NULL,
                mode TEXT DEFAULT 'pulse',
                sets INTEGER DEFAULT 6,
                reps INTEGER DEFAULT 6,
                total_reps INTEGER DEFAULT 36,
                duration_seconds INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)


def _sync_squat_json(db):
    """squat_logs 테이블 이력을 squat_logs.json으로 동기화 (마이그레이션 시 유실 방지)"""
    rows = db.execute(
        "SELECT id, log_date, mode, sets, reps, total_reps, duration_seconds, created_at "
        "FROM squat_logs ORDER BY log_date ASC, id ASC"
    ).fetchall()
    payload = [
        {
            "id": int(r[0]),
            "log_date": str(r[1])[:10],
            "mode": str(r[2] or "pulse"),
            "sets": int(r[3] or 0),
            "reps": int(r[4] or 0),
            "total_reps": int(r[5] or 0),
            "duration_seconds": int(r[6] or 0),
            "created_at": str(r[7] or ""),
        }
        for r in rows
    ]
    workspace_dir = _BASE_DIR.parent.parent
    for folder in [_BASE_DIR, workspace_dir / "cowork" / "healthy", workspace_dir / "utils" / "healthy"]:
        if folder.exists():
            try:
                with open(folder / "squat_logs.json", "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=2)
            except Exception:
                pass


def _get_home_exercise_maps(db, start_date: str = None, end_date: str = None):
    """날짜별 스쿼트(mode != 'calf')와 카프레이즈(mode == 'calf') 완료 집계 딕셔너리 쌍 반환"""
    _ensure_squat_table(db)
    if start_date and end_date:
        rows = db.execute(
            "SELECT log_date, mode, sets, reps, total_reps, duration_seconds "
            "FROM squat_logs WHERE log_date >= ? AND log_date <= ? ORDER BY id ASC",
            (start_date, end_date),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT log_date, mode, sets, reps, total_reps, duration_seconds "
            "FROM squat_logs ORDER BY id ASC"
        ).fetchall()

    squat_agg, calf_agg = {}, {}
    for r in rows:
        ds = str(r[0])[:10]
        mode = str(r[1] or "pulse")
        sets = int(r[2] or 0)
        reps = int(r[3] or 0)
        total_reps = int(r[4] or (sets * reps))
        dur = int(r[5] or 0)
        target_agg = calf_agg if mode == "calf" else squat_agg
        entry = target_agg.setdefault(ds, {
            "count": 0,
            "total_sets": 0,
            "total_reps": 0,
            "duration_seconds": 0,
            "last_mode": mode,
            "last_sets": sets,
            "last_reps": reps,
        })
        entry["count"] += 1
        entry["total_sets"] += sets
        entry["total_reps"] += total_reps
        entry["duration_seconds"] += dur
        entry["last_mode"] = mode
        entry["last_sets"] = sets
        entry["last_reps"] = reps

    for agg in (squat_agg, calf_agg):
        for ds, info in agg.items():
            if info["count"] == 1:
                info["label"] = f"{info['last_sets']}×{info['last_reps']}"
            else:
                info["label"] = f"{info['count']}회 · {info['total_reps']}회"
    return squat_agg, calf_agg


@app.route("/api/squat/logs", methods=["GET"])
def api_squat_logs():
    """스쿼트 완료 이력 조회"""
    with get_db() as db:
        _ensure_squat_table(db)
        rows = db.execute(
            "SELECT id, log_date, mode, sets, reps, total_reps, duration_seconds, created_at "
            "FROM squat_logs ORDER BY log_date DESC, id DESC LIMIT 50"
        ).fetchall()
    return jsonify({
        "status": "success",
        "logs": [
            {
                "id": int(r[0]),
                "log_date": str(r[1])[:10],
                "mode": str(r[2] or "pulse"),
                "sets": int(r[3] or 0),
                "reps": int(r[4] or 0),
                "total_reps": int(r[5] or 0),
                "duration_seconds": int(r[6] or 0),
                "created_at": str(r[7] or ""),
            }
            for r in rows
        ],
    })


@app.route("/api/squat/complete", methods=["POST"])
def api_squat_complete():
    """스쿼트 가이드 완료 기록 저장"""
    body = request.get_json(silent=True) or {}
    target_str = str(body.get("date") or date.today().strftime("%Y-%m-%d"))[:10]
    try:
        datetime.strptime(target_str, "%Y-%m-%d")
    except ValueError:
        return jsonify({"status": "error", "message": "Invalid date format"}), 400

    mode = str(body.get("mode") or "pulse")[:32]
    sets = max(1, int(body.get("sets") or 6))
    reps = max(1, int(body.get("reps") or 6))
    total_reps = max(1, int(body.get("total_reps") or (sets * reps)))
    duration_seconds = max(0, int(body.get("duration_seconds") or 0))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with get_db() as db:
        _ensure_squat_table(db)
        cur = db.execute(
            "INSERT INTO squat_logs (log_date, mode, sets, reps, total_reps, duration_seconds, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (target_str, mode, sets, reps, total_reps, duration_seconds, now_str),
        )
        new_id = cur.lastrowid
        db.commit()
        _sync_squat_json(db)

    return jsonify({
        "status": "success",
        "id": new_id,
        "log_date": target_str,
        "mode": mode,
        "sets": sets,
        "reps": reps,
        "total_reps": total_reps,
        "duration_seconds": duration_seconds,
    })


@app.route("/api/squat/<int:log_id>", methods=["DELETE"])
def api_squat_delete(log_id: int):
    """스쿼트 완료 기록 취소(삭제)"""
    with get_db() as db:
        _ensure_squat_table(db)
        db.execute("DELETE FROM squat_logs WHERE id = ?", (log_id,))
        db.commit()
        _sync_squat_json(db)
    return jsonify({"status": "success", "deleted_id": log_id})



def main():
    port = int(os.getenv("HEALTHY_PORT", 5005))
    print(f"[*] Starting Baramgil Health Dashboard on http://0.0.0.0:{port} (Active DB: {DB_TYPE})")
    app.run(host="0.0.0.0", port=port, debug=True)


if __name__ == "__main__":
    main()
