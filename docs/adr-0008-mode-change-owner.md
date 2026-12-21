# ADR 0008：モードの変更は一か所で管理する

## 背景

`review → study` の処理が二か所に実装されていました。

```text
PUT /topics/{path}/sessions/{id}/mode
mastery_mode tool
```

それぞれが独自に遷移を検出し、古い復習カードを破棄し、`mastery_session_mode` と `mastery_review_handoff` を書き込んでいました。二つの実装は次第に食い違い、API 側では一度カードを消去したのに引き継ぎの情報を書き忘れ、ツール側では一度 `service` を作成前に使っていました。

## 決定

遷移は `capabilities/mastery/binding.py::change_mode` が管理します。

```python
async def change_mode(session_id, path_id, requested, store) -> bool:
    # returns True when this was review -> study
```

この関数は次の処理を行います。

1. セッションの設定から以前のモードを読み取ります。
2. review → study のとき、操作中のやり取りを破棄します。
3. `mastery_session_mode` を保存します。
4. ADR 0007 で定めた管理元を通じて `mastery_review_handoff` を保存します。

API と `mastery_mode` ツールは、この関数を呼び出すだけです。同じターンの中で使うループのフラグは引き続き設定できますが、どちらの設定にも直接書き込みません。

## 影響

- 遷移の表は一つになり、修正する場所も一か所になります。
- 引き継ぎを開始したかどうかについて、API とツールの判断が食い違うことはありません。
- 新しいモードの組み合わせ（例：outline → review）は、一つの関数に追加します。
- `binding.py` がモードと引き継ぎの境界になるため、小さく保ちます。

## 採用しなかった案

- 設定の書き込みだけを行う共通の関数を用意する案：カードの後始末は重複したままになります。
- 遷移の処理をルーターに移す案：ツールからルーターを呼び出せません。
- `tools.py` に移す案：API が状態を扱うためにツールのモジュールを読み込むことになります。
