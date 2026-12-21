# リリースの手順

二つの手順を、意図的に分けて運用します。

## 短い手順　日々の修正

```text
edit critical files
-> sync the test build and restart the test instance
-> browser / Playwright / error-test
-> commit
```

この手順では、1.5 GB のインストーラーは作成しません。更新するのは、動作中のインストール環境とフロントエンドのミラーだけです。

`scripts/smoke_gate.ps1` は、コミット前に最低限満たすべき確認です。

```text
py_compile
source/mirror gate
optional Vitest (-WithFrontend)
```

## リリースの手順　配布するときだけ

次の条件をすべて満たした後にだけ実行します。

```text
working tree is clean
the relevant error-test report passed
version identity is agreed
```

その後、次の順に進めます。

```text
build frontend
-> build payload excluding optional MinerU
-> self-test + CRC + entry-policy
-> empty-directory install
-> prepare_install.py 12/12
-> regenerate PACKAGE-STATUS.json and SHA256SUMS.txt
-> rebuild outer ZIP
```

リリースの生成物は、動作中のインストール環境が変わったことの証拠にはなりません。配信されているバンドルを別に確認してください。

## バージョン管理

- 動作の修正は、新しいインストーラーを作らずに、動作中のインストール環境へ反映できます。
- インストーラーの再作成はリリースとして扱います。識別情報を更新し、再作成し、何もない状態からインストールし直します。
- 以前のインストーラーを、現在の修正を含むものとして示さないでください。
