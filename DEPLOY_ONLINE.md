# 웹/모바일에서 바로 실행하기 (설치 없이 주소만 열기)

비유: 지금까지는 "내 집(PC)에 주방을 차리는" 방식이었다면, 이제는 "인터넷 식당(서버)을 열고 휴대폰은 손님으로 가는" 방식입니다.
휴대폰·PC 모두 **주소(URL)만 열면** 되고, 홈 화면에 추가하면 앱처럼 쓸 수 있습니다.

> 이 프로그램은 음성인식·AI 모델(PyTorch)을 쓰므로 Vercel/Netlify 같은 가벼운 서버리스에는 올릴 수 없습니다.
> 메모리 4GB 이상 + 파일 저장 공간이 있는 Docker 서버가 필요합니다.

## 방법 A. Hugging Face Spaces (가장 쉬움, 무료 CPU 16GB)
1. https://huggingface.co 가입 → 우측 상단 **New → Space**
2. 이름 입력, SDK 는 **Docker → Blank**, 공개 범위는 **Private(비공개)** 권장 → Create
3. 이 폴더의 모든 파일을 Space 에 업로드(Files → Add file → Upload files).
   - `deploy/huggingface_README.md` 의 내용을 Space 의 **README.md** 로 덮어쓰기(맨 위 --- 설정이 필수)
4. Settings → Variables and secrets → **New secret**: 이름 `ACCESS_TOKEN`, 값은 나만 아는 긴 문자열
5. 몇 분 빌드 후 Space 주소를 열고 주소 뒤에 `?token=내토큰` 을 붙여 접속
6. 휴대폰 브라우저(크롬/사파리)에서 같은 주소 → 메뉴 → **홈 화면에 추가**
   - 무료 Space 는 일정 시간 안 쓰면 잠들고, 저장 공간이 영구가 아닙니다(재시작 시 학습 데이터 초기화 가능). 학습 기록을 오래 보관하려면 유료 영구 저장소 또는 방법 B 를 쓰세요.

## 방법 B. Render (영구 디스크 포함, 월 비용 발생)
1. 이 폴더를 GitHub 저장소에 올림 → https://render.com → New → **Blueprint** → 저장소 선택
2. `render.yaml` 이 자동 적용됨(디스크 1GB, ACCESS_TOKEN 자동 생성). 배포 후 Environment 에서 토큰 값을 확인
3. 주소 뒤에 `?token=토큰` 붙여 접속 → 홈 화면에 추가

## 방법 C. 내 서버/집 PC 에서 Docker
```
docker build -t vpa .
docker run -d -p 7860:7860 -e ACCESS_TOKEN=나만아는값 -v vpa-data:/data vpa
```

## 꼭 지킬 것
- **ACCESS_TOKEN 없이 공개하지 마세요.** 음성 데이터가 인터넷에 열립니다.
- 첫 분석은 음향모델(약 1GB)을 내려받아 수 분 걸립니다. 이후는 빠릅니다.
- 마이크 녹음은 **https 주소**에서만 허용됩니다(Space/Render 는 자동 https).
- 무료 CPU 에서는 긴 음원(3분 이상) 분석이 느립니다. 짧게 나눠 올리세요.
