# ADR 0022 課堂の取り消し、退場、入力容量の担当

> 番号 0020 が別の決定記録と重複していたため、0022 に変更しました。

## 背景

10 月に公開した `upstream/OpenMAIC/tests/r9-*.test.ts` は、課堂の音声の取り消し、終了後の録音と描画の停止、資料を切り詰めない入力容量、画像入力の検証を取り決めとして記述していました。対応する実装はソースに入っておらず、43 件のテストが失敗し、型検査と ESLint も通っていませんでした。今回の変更で、各動作の担当を次のとおり一つに決めて実装します。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| 音声プロバイダーへの通信の取り消し（開始前の拒否、取り消し後に届いた応答の破棄、SDK と呼び出し元の取り消しの結合、タイムアウトとの区別） | `lib/server/audio-provider-fetch.ts` |
| 音声認識と読み上げの呼び出し単位の取り消し | `lib/audio/asr-providers.ts`、`lib/audio/tts-providers.ts`（`ASRModelConfig.signal`、`TTSModelConfig.onCompleted`） |
| 録音の終了とアンマウント時の退場（マイクの停止、送信中の文字起こしの中止、遅れて届いた結果の破棄） | `lib/hooks/use-audio-recorder.ts` |
| 課堂を切り替えた後の描画と効果の遮断 | `lib/action/engine.ts`（課堂ごとの所有者の確認）、停止と中止の伝達は `lib/playback/engine.ts` |
| 思考設定の既定値（対応する最も高い段階。利用者が選んだ値は変えない） | `lib/ai/thinking-config.ts`、モデルの出力上限への調整は `lib/server/resolve-model.ts` |
| 課堂の入力容量と資料の扱い（切り詰めない、収まらない場合は範囲の縮小を求める） | `lib/server/source-grounding.ts`、`lib/document/bundle.ts` |
| 画像入力の検証と出力量の割り当て | `lib/server/classroom-image-input.ts` |

既定の思考予算だけは、長い資料で残りの出力が足りない場合に `classroomOutputTokens` が残りの出力に合わせて下げます。利用者や経路が選んだ予算は下げず、範囲の縮小を求めるエラーを返します。`resolveModel` は既定値かどうかを `thinkingIsDefault` で返します。

## 確認

`upstream/OpenMAIC` で `npx vitest run`、`npx vitest run -c vitest.r9.config.ts`、`npx vitest run -c vitest.review.config.ts`、`npx tsc --noEmit -p tsconfig.json`、`npx eslint .`、`node scripts/check-i18n-keys.mjs` を実行します。実機の Windows、Electron、実際のモデルでの確認は別途必要です。
