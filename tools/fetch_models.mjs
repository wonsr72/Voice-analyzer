// (선택) 음성인식 모델을 미리 내려받아 models/ 폴더에 넣어 두는 도구. 넣어 두면 사이트에 모델이 함께 올라가서
// 사용자가 허깅페이스에 접속하지 않아도 됩니다.  사용: node tools/fetch_models.mjs tiny   (또는 base)
// 주의: 깃허브는 파일 1개 100MB 제한이 있어 tiny/base 만 가능합니다. small 은 넷리파이에만 올리세요.
// 이 도구는 개발 환경(허깅페이스 차단)에서는 실행해 보지 못했습니다. 실패하면 메시지를 알려 주세요.
import fs from 'node:fs/promises';
import path from 'node:path';
const size = process.argv[2] || 'base';
if (!['tiny', 'base', 'small'].includes(size)) { console.error('tiny / base / small 중 하나'); process.exit(1); }
const repo = `Xenova/whisper-${size}`;
const out = path.join(new URL('../models/', import.meta.url).pathname, repo);
const info = await (await fetch(`https://huggingface.co/api/models/${repo}`)).json();
const want = f => !f.startsWith('.') && f !== 'README.md' && (!f.startsWith('onnx/') || /^onnx\/(encoder_model_quantized|decoder_model_merged_quantized)\.onnx$/.test(f));
for (const { rfilename: f } of info.siblings.filter(s => want(s.rfilename))) {
  const res = await fetch(`https://huggingface.co/${repo}/resolve/main/${f}`);
  if (!res.ok) { console.error('실패', f, res.status); process.exit(1); }
  const buf = Buffer.from(await res.arrayBuffer());
  await fs.mkdir(path.dirname(path.join(out, f)), { recursive: true });
  await fs.writeFile(path.join(out, f), buf);
  console.log('저장', f, (buf.length / 1e6).toFixed(1) + 'MB');
}
console.log('끝! 이제 사이트를 다시 올리면 모델이 함께 배포됩니다.');
