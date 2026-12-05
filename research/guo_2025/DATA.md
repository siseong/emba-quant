# 데이터와 출처

| 입력 파일 | 범위와 단위 | 출처 및 처리 |
| --- | --- | --- |
| [monthly_price_returns.csv](data/monthly_price_returns.csv) | 1998-01\~2025-12, 336개월. 코스피·코스닥 가격수익률은 소수 단위. | DataGuide의 [일별 종가지수 원본](../../data/original/dataguide/kospi_kosdaq_daily_price.xlsx)에서 각 달 마지막 거래일의 종가를 전월 마지막 거래일 종가로 나누고 1을 뺐다. 일별 원본과 종목 파일은 참조 위치에서 관리한다. |
| KRX 코스피 TR·코스닥 TR 월말 수준 | 기준일 2011년 1월 3일, 발표일 2018년 12월 24일. 2011-01\~2025-12 월말 수준 180개, 2011-02부터 월 수익률 179개. | KRX 원화 총수익지수 `KGG01T`·`QGG01T`. 마지막 거래일을 가격지수와 대조했다. 아래 수집 명령으로 `generated/sources/`에서 원자료를 받는다. |
| [kosis_kospi_valuation.csv](data/kosis_kospi_valuation.csv), [kosis_kosdaq_valuation.csv](data/kosis_kosdaq_valuation.csv) | 2004-01\~2025-12. `per`, `pbr`은 배수이고 `dy_pct`는 %. 초기 결측은 빈 필드. | 한국거래소 작성·KOSIS 제공. 코스피 표 S0032·S0033·S0034, 코스닥 표 S0072·S0073·S0074. 공개 가능 시점에 여유를 두기 위해 한 달 늦춰 투입했다. |
| [dart_preliminary_monthly_counts.csv](data/dart_preliminary_monthly_counts.csv) | 2008\~2012년 월별 건수, 총 6,871 기업·달력분기. | DART 잠정실적 공정공시에서 정정을 제외하고 코스피·코스닥 기업별 달력 분기의 첫 해당 공시만 집계했다. 코스피와 코스닥을 합산하고 기업별 가중치는 동일하다. |
| KIMCHI 월간 팩터 원본 | 시가총액 가중 CSV. 2013-01\~2025-12에 필요한 일곱 계열이 모두 있다. 수익률은 소수 단위. | KIMCHI Data Library에서 다운로드. 원본은 `generated/kimchi/`에 저장하며 [다운로드 기록과 SHA-256](results/kimchi_source_manifest.csv)을 제공한다. |
| 미국 원본 입력과 저자 기대 출력 | Harvard Dataverse v1.0. | 실행 시 공식 배포처에서 내려받고 SHA-256을 확인한다. 한국 예측 확장의 미국 신호에는 `strategy.tab`을 사용한다. 미국 표 5는 패키지의 일별 수익률을 사용한다. 한국 표 5의 일별 수익률은 DataGuide 일별 종가지수에서 계산했다. |

[KRX 총수익지수 설명](https://index.krx.co.kr/contents/MKD/03/0306/03060600/MKD03060600.jsp) · [코스피 가치평가](https://kosis.kr/statHtml/statHtml.do?orgId=343&tblId=DT_343_2010_S0033) · [코스닥 가치평가](https://kosis.kr/statHtml/statHtml.do?orgId=343&tblId=DT_343_2010_S0073) · [DART 공시통합검색](https://dart.fss.or.kr/dsab007/main.do) · [미국 재현 패키지](https://doi.org/10.7910/DVN/AFOM9J)

DataGuide의 월간 `1개월전대비수익률`은 전월 마지막 거래일 대비 수익률과 달라질 수 있다. 예를 들어 2008년 11월 코스피는 월간 파일에서 **+7.70%**, 두 달의 마지막 거래일 종가를 비교하면 **−3.32%**다. 이번 실험은 후자를 사용한다.

### 재수집과 변환

수업 가상환경에서 아래 명령을 저장소 루트 기준으로 실행한다. 수집 코드에는 `openpyxl`, `requests`, `beautifulsoup4`가 추가로 필요하다. 결과는 검토 후 `data/` 스냅샷과 대조한다.

```sh
python research/guo_2025/sources/prepare_market_prices.py \
  --workbook data/original/dataguide/kospi_kosdaq_daily_price.xlsx \
  --output research/guo_2025/generated/sources/monthly_price_returns.csv
python research/guo_2025/sources/collect_krx_total_return.py \
  --output research/guo_2025/generated/sources/krx_total_return_month_end.csv
python research/guo_2025/sources/collect_kosis_valuation.py \
  --output-dir research/guo_2025/generated/sources
python research/guo_2025/sources/collect_dart.py \
  --directory research/guo_2025/generated/sources
```

KRX 지수 원본과 DART 건별 자료는 수집 시 `generated/`에 보관한다. 팀 공유 데이터는 월별 집계다.

### 한국 팩터 사용

KIMCHI의 **Fama-French → Monthly → Value weighted**에서 `RM`, `RMRF`, `SMB`, `HML`, `MOM`, `RMW`, `CMA`를 선택해 받은 공개 CSV를 사용한다. 실행 스크립트는 `section=returns`만 골라 보유월에 결합한다. 제공자 방법론상 `RMRF`는 코스피 시장수익률에서 월 단위로 환산한 CD 91일 금리 기반 무위험수익률을 뺀 것이다. 한국 예비 알파에서는 공개 SMB 한 계열을 두 팩터 사양에 공통 사용한다. [KIMCHI Data Library의 Methodology 탭](https://henryquant.shinyapps.io/kimchi/)

### 본 검증에 추가로 필요한 입력

### 공통 포맷

UTF-8 CSV, 한 줄 헤더, 쉼표 구분, 소수점 점, 결측은 빈 필드로 저장한다. 월은 `YYYY-MM`, 날짜는 `YYYY-MM-DD`, 타임스탬프는 ISO 8601과 `+09:00`을 사용한다. 모든 수익률과 비율은 소수 단위(2%는 `0.02`), 금액은 원, 시총은 명목 원으로 맞춘다. 식별자는 문자열로 처리하고 선행 0을 보존한다. 원본 파일과 함께 추출 날짜, 공급처 및 항목 코드, 시장 범위, 통화, 배당·상장폐지 처리, 가용 시작월을 기록한다.

| 파일과 키 | 열 | 받아야 하는 자료와 가공 |
| --- | --- | --- |
| `market_monthly.csv` · `market_id,month` | `market_id,month,month_end_trade_date,market_total_return,market_price_return` | KRX/DataGuide의 동일 시장에 대한 원화 총수익률지수와 가격지수. 마지막 거래일 지수 수준의 전월 대비 변화율. 배당 제외 가격수익률은 민감도 용도. 통합시장은 공식 통합 총수익률지수를 확보하거나, 동일 유니버스의 직전 월말 시총 가중 개별 종목 총수익률로 구축. |
| `factors_monthly.csv` · `market_id,month` | `market_id,month,rf,mkt_rf,smb_ff3,hml,mom,smb_ff5,rmw,cma` | 한국 단일 시장의 원화 월 팩터. `rf`는 해당 보유월에 실현되는 단기 안전자산 수익률, `mkt_rf`는 같은 범위의 시장 초과수익률. 1개월 수익률이 없으면 ECOS에서 직전 월 마지막 가용 거래일의 일별 91일 CD 연율을 받아 `(1+y)^(days/365)-1`로 변환하고 대용치임을 기록. `days`는 두 월말 거래일 사이의 일수. FF3·FF5의 SMB는 별개 열로 유지. |
| `earnings_events.csv` · `issuer_id,fiscal_period_end` | `issuer_id,security_id,fiscal_period_end,report_kind,first_public_at,receipt_no,market_id,pre_event_mcap_krw` | OpenDART/거래소 또는 DataGuide의 최초 공개 실적과 매칭 자료. 잠정실적·정기보고서 중 해당 분기 이익이 최초 공개된 건을 보존하고 정정은 최초 날짜를 대체하지 않음. 국내 시간 기준으로 월을 파악하고 공개 시각이 없으면 거래에 사용하는 가용 시점은 다음 거래일로 처리. 시총은 최초 공개 전 마지막 거래일, 식별자는 DART 고유번호와 ISIN의 당시 매핑. 한 기업의 복수 주식은 주 보통주로 매핑하고 회계 분기별 한 번 집계. |
| `valuation_monthly.csv` · `market_id,month` | `market_id,month,dp,ep,bm,de,roe` | 표 4의 방법 0·4·7에 필요. 동일 한국 시장 유니버스로 월말 시총과 그 달 말까지 공시된 최근 12개월 현금배당 합계 및 지배주주 순이익, 최신 공시 지배주주 자본을 받는다. 집계액으로 `dp=D/P`, `ep=E/P`, `bm=B/P`, `de=D/E`, `roe=E/B` 계산. 분모가 0 이하일 때 해당 비율은 결측 처리. 시계열의 과거 구간을 최신 정정치로 덮어쓰지 않는다. |
| `stocks_monthly.csv` · `security_id,month` | `security_id,issuer_id,month,market_id,security_type,total_return,market_cap_krw,listed_from,listed_through` | 팩터 또는 통합지수 자체 계산 시 요청. DataGuide/KRX에서 당시 상장된 보통주 전체의 월 총수익률, 시총, 상장 이력을 받는다. 상장폐지 종목과 마지막 회수 가치/상폐 수익률까지 포함하고, 제공되지 않는 상폐 수익률은 결측으로 기록한다. |
| `fundamentals.csv` · `issuer_id,fiscal_period_end,available_at` | `issuer_id,fiscal_period_end,available_at,book_equity_krw,total_assets_krw,revenue_krw,cogs_krw,sga_krw,interest_expense_krw` | 팩터 자체 계산 시 요청. DataGuide 또는 OpenDART에서 연간 연결 기준 자본, 자산, 수익성 입력 및 발표일을 받는다. 포트폴리오 형성일에 공개된 버전만 사용. 이전 두 회계연도 자산이 필요한 만큼 1996·1997년 자료도 가능한 범위에서 요청. |

시장 총수익률로 표 2 및 표 4의 방법 1·2·3·5·6을 계산할 수 있다. 표 A3의 팩터 회귀는 시장과 팩터 파일, 한국 공시 달력 검증은 공시 파일, 표 4의 가치평가 기준까지 대조하려면 가치평가 파일을 추가한다. 팩터 자료를 받으면 산출 방법과 커버리지를 함께 확인한다. 직접 구성할 때는 한국 유니버스 내부에서 FF의 연간 2×3 규모·가치/수익성/투자 포트폴리오와 월간 2×3 규모·모멘텀을 적용한다. 모멘텀은 보유월 기준 \(t-12\)–\(t-2\)의 누적 수익률을 쓴다. [OpenDART 가이드](https://opendart.fss.or.kr/guide/main.do?apiGrpCd=DS001) · [ECOS](https://ecos.bok.or.kr/) · [Fama–French 자료 및 명세](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html)
