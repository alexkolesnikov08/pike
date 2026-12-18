# CPU-проба Pike на Kaggle

`kernel.py` — готовый Kaggle kernel (CPU-only), который:

1. печатает окружение (CPU, память, cgroup-лимиты, компиляторы);
2. клонирует публичный репозиторий Pike на коммите `207ab6e`, собирает его и P2-базу `e9db572`;
3. скачивает закреплённые книгу `8moves_v3.pgn` и fastchess v1.8.3-alpha (Linux x86-64), проверяет SHA256 книги;
4. запускает `bench`, `go depth 12`, короткие матчи fastchess при concurrency 4/8 и `tools/measure.py ab` для
   `screen-1+0.05` (100 пар) и `ab-10+0.1` (20 пар);
5. пишет только малые результаты в `/kaggle/working/results` и `/kaggle/working/summary.json` (тяжёлые
   исходники/сборки удаляются в конце).

## Запуск

```sh
# из корня репозитория
cp -R docs/research/kaggle_cpu /tmp/pike-kaggle
mv /tmp/pike-kaggle/kernel-metadata.template.json /tmp/pike-kaggle/kernel-metadata.json
# заменить YOUR_KAGGLE_USERNAME на свой логин Kaggle в kernel-metadata.json
kaggle kernels push -p /tmp/pike-kaggle -t 2400

kaggle kernels status <owner>/pike-cpu-bench
kaggle kernels logs <owner>/pike-cpu-bench > /tmp/pike-kaggle.log
kaggle kernels output <owner>/pike-cpu-bench -p /tmp/pike-kaggle-out
```

Требуется настроенный Kaggle CLI (`kaggle config view` без вывода секретов) и включённый интернет в kernel
(`enable_internet: true`, в метаданных уже стоит). Доступ к Kaggle Secrets/токенам не нужен: репозиторий и
данные публичные, SHA256 книги проверяется в kernel.

## Важные оговорки

- На CPU-инстансе Kaggle 4 vCPU (2 физических ядра × 2 SMT). `fastchess` отказывается запускаться с
  `-concurrency 8`, если CPUs меньше 8. Kernel создаёт обёртку `fastchess-force`, которая для реальных матчей
  добавляет `-force-concurrency` (в манифест попадает SHA обёртки, не самого бинаря).
- Профили `tools/measure.py` фиксируют `concurrency=8`. Для строгих гейтов на Kaggle лучше заранее решить,
  считать ли `-force-concurrency` допустимым или завести отдельный профиль `concurrency=4` (это изменение
  протокола, а не этого исследования).
- Замер `ab-10+0.1` на 20 парах с PikeP3 против PikeP2 может дать 100% побед и `-nan` в строке `WL/DD Ratio`;
  `tools/measure.py` в этом случае помечает прогон VOID из-за токена `-nan`. Это не проблема таймингов:
  терминации все `normal`, время замера валидно.
