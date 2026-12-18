"""팀 한글 이름. DB 의 name(영문)은 구단 매칭 등에 그대로 쓰고, 화면 표시에만 사용한다."""
TEAM_KO = {
    # EPL
    'Arsenal': '아스널', 'Aston Villa': '애스턴 빌라', 'Bournemouth': '본머스', 'Brentford': '브렌트퍼드',
    'Brighton': '브라이턴', 'Chelsea': '첼시', 'Crystal Palace': '크리스탈 팰리스', 'Everton': '에버턴',
    'Fulham': '풀럼', 'Ipswich': '입스위치', 'Leicester': '레스터', 'Liverpool': '리버풀', 'Man City': '맨시티',
    'Man United': '맨유', 'Newcastle': '뉴캐슬', 'Nottm Forest': '노팅엄', 'Southampton': '사우샘프턴',
    'Tottenham': '토트넘', 'West Ham': '웨스트햄', 'Wolves': '울버햄프턴',
    # 라리가
    'Alaves': '알라베스', 'Athletic': '아틀레틱', 'Atletico': '아틀레티코', 'Barcelona': '바르셀로나', 'Betis': '베티스',
    'Celta': '셀타', 'Espanyol': '에스파뇰', 'Getafe': '헤타페', 'Girona': '지로나', 'Las Palmas': '라스팔마스',
    'Leganes': '레가네스', 'Mallorca': '마요르카', 'Osasuna': '오사수나', 'Rayo': '라요', 'Real Madrid': '레알 마드리드',
    'Real Sociedad': '레알 소시에다드', 'Sevilla': '세비야', 'Valencia': '발렌시아', 'Valladolid': '바야돌리드',
    'Villarreal': '비야레알',
    # 세리에 A
    'Atalanta': '아탈란타', 'Bologna': '볼로냐', 'Cagliari': '칼리아리', 'Como': '코모', 'Empoli': '엠폴리',
    'Fiorentina': '피오렌티나', 'Genoa': '제노아', 'Inter': '인테르', 'Juventus': '유벤투스', 'Lazio': '라치오',
    'Lecce': '레체', 'Milan': 'AC 밀란', 'Monza': '몬차', 'Napoli': '나폴리', 'Parma': '파르마', 'Roma': 'AS 로마',
    'Torino': '토리노', 'Udinese': '우디네세', 'Venezia': '베네치아', 'Verona': '베로나',
    # 분데스리가
    'Augsburg': '아우크스부르크', 'Bayern': '바이에른 뮌헨', 'Bochum': '보훔', 'Dortmund': '도르트문트',
    'Frankfurt': '프랑크푸르트', 'Freiburg': '프라이부르크', 'Gladbach': '묀헨글라트바흐', 'Heidenheim': '하이덴하임',
    'Hoffenheim': '호펜하임', 'Holstein Kiel': '홀슈타인 킬', 'Leipzig': '라이프치히', 'Leverkusen': '레버쿠젠',
    'Mainz': '마인츠', 'St. Pauli': '장크트파울리', 'Stuttgart': '슈투트가르트', 'Union Berlin': '우니온 베를린',
    'Werder': '베르더 브레멘', 'Wolfsburg': '볼프스부르크',
    # 승격·강등으로 들어올 수 있는 팀
    'Leeds': '리즈', 'Sunderland': '선덜랜드', 'Burnley': '번리', 'Coventry': '코번트리', 'Hull': '헐 시티',
    'Elche': '엘체', 'Levante': '레반테', 'Oviedo': '오비에도', 'Santander': '라싱 산탄데르', 'La Coruna': '데포르티보',
    'Malaga': '말라가', 'Sassuolo': '사수올로', 'Pisa': '피사', 'Cremonese': '크레모네세', 'Frosinone': '프로시노네',
    'Hamburg': '함부르크', 'Koln': '쾰른', 'Schalke': '샬케', 'Elversberg': '엘버스베르크', 'Paderborn': '파더보른',
}


def team_ko(name):
    """표에 없는 팀(K리그 등 이미 한글)은 그대로."""
    return TEAM_KO.get(name, name)
