// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "position.h"
#include "tt.h"

#include <array>
#include <atomic>
#include <cstdint>
#include <functional>
#include <vector>

namespace pike {

class SyzygyTablebase;

// Оценка TB-победы/поражения: заметно ниже матовой области (MATE=31000),
// чтобы |score| не попадал в матовые проверки и UCI печатал cp, а не mate.
constexpr int kTbWin = 20000;

struct SearchTablebaseConfig {
    const SyzygyTablebase* tb = nullptr;
    int probe_depth = 1;
    int probe_limit = 7;
    bool fifty_move_rule = true;
};

// Явный предел глубины итераций поиска: глубина 50000/INT_MAX из UCI
// зажимается сюда — переполнение ++depth и неограниченные итерации
// невозможны (кап <= 128, history/depth*depth считаются в 64 битах).
constexpr int kMaxSearchDepth = 128;

struct SearchLimits {
    int depth = 0;            // 0 — выбрать по времени/по умолчанию
    long long movetime = -1;  // мс, -1 — без ограничения; жёсткий дедлайн без soft-гейта
    long long soft_time = -1; // оптимум TM, мс; проверяется между итерациями
    long long hard_time = -1; // жёсткий предел TM, мс; проверяется в поиске
    long long nodes = 0;      // 0 — без ограничения
    bool infinite = false;
    std::vector<Move> searchmoves; // пусто — без ограничения корневых ходов
};

struct SearchInfo {
    int depth = 0;
    int score = 0;
    std::uint64_t nodes = 0;
    int time_ms = 0;
    std::vector<Move> pv;
};

struct SearchResult {
    Move best = MOVE_NONE;
    int score = 0;
    int depth = 0;
    std::uint64_t nodes = 0;
    // Предсказанный ответ соперника после best: второй ход PV (если он
    // легален после best), иначе TT-ход дочерней позиции, проверенный на
    // легальность. MOVE_NONE — предсказания нет (терминал/0000/нет данных).
    Move ponder = MOVE_NONE;
};

using SearchInfoCallback = std::function<void(const SearchInfo&)>;

// Тестовый шов времени поиска: возвращает прошедшие миллисекунды с начала
// поиска. Пустой колбэк (прод по умолчанию) — реальные steady_clock.
// Фейковые часы в тестах двигают время детерминированно из on_info,
// без sleep и зависимости от планировщика.
using SearchElapsedCallback = std::function<long long()>;

struct TimeBudget {
    long long soft_ms;
    long long hard_ms;
};

// Максимальный горизонт часов и бюджета — 24 ч (насыщение всех входов).
constexpr long long kMaxTimeBudgetMs = 24LL * 60 * 60 * 1000;

// UCI-опция Move Overhead: запас на передачу хода/оверхед интерфейса.
constexpr int kDefaultMoveOverheadMs = 30;
constexpr int kMinMoveOverheadMs = 0;
constexpr int kMaxMoveOverheadMs = 5000;

// Порог скачка оценки между итерациями, cp. Скачок больше порога (включая
// переходы в мат/из мата: их |diff| заведомо больше) помечает итерацию
// нестабильной, чтобы поиск не останавливался на soft-гейте.
constexpr int kScoreJumpCp = 50;

// Прогноз длительности следующей итерации: консервативный множитель 2 к
// времени последней итерации. Насыщение 24 ч, неположительный вход -> 0.
constexpr int kNextIterFactor = 2;

// Чистый расчёт бюджета времени (насыщение 24 ч, см. реализацию).
// remaining_ms < 0 -> {-1, -1} (нет данных о часах).
// move_overhead_ms зажимается в [0, 24 ч] (отрицательный = 0), вычитается из
// остатка до расчёта usable; overhead >= remaining даёт {0, 0}.
// opponent_remaining_ms < 0 — часы соперника неизвестны (поведение прежнее).
// Если часы соперника известны и не превышают половины нашего остатка
// (у нас минимум двукратный запас), soft умножается на 6/5, но не выше hard:
// hard и hard_cap (0.81 * usable) не меняются, риск таймфорфейта не растёт.
TimeBudget compute_time_budget(long long remaining_ms, long long increment_ms, int movestogo,
                               long long move_overhead_ms = kDefaultMoveOverheadMs,
                               long long opponent_remaining_ms = -1);

// Прогноз следующей итерации по длительности последней: 0 при <= 0,
// kNextIterFactor * last_iter_duration_ms с насыщением на 24 ч. Чистая функция.
long long forecast_next_iteration_ms(long long last_iter_duration_ms) noexcept;

// Скачок оценки между итерациями: |score - prev_score| > kScoreJumpCp.
// Арифметика в 64 битах (без UB на INT_MIN/INT_MAX). Переходы в мат/из мата
// считаются нестабильностью (их разница велика), но поиск по мату и так
// завершается отдельно. Чистая функция.
bool is_score_jump(int prev_score, int score) noexcept;

// Soft-гейт между итерациями поиска. soft_ms < 0 — гейт и прогноз отключены
// (movetime/infinite/depth/nodes). Для стабильной итерации: не начинаем, если
// elapsed > soft/2 ИЛИ elapsed + forecast(last_iter_duration) > soft.
// Для нестабильной итерации (unstable_last): soft-гейт и soft-прогноз не
// применяются, но если hard_ms >= 0 и elapsed + forecast > hard_ms — не
// начинаем (заведомо не успеваем до жёсткого дедлайна). hard_ms < 0 — без
// hard-прогноза (прежнее поведение). Чистая функция — тестируется truth table.
bool should_stop_for_soft_budget(long long elapsed_ms, long long soft_ms, bool unstable_last,
                                 long long last_iter_duration_ms = 0,
                                 long long hard_ms = -1) noexcept;

// Решение о старте очередной итерации в run(): первая итерация (depth<=1)
// стартует всегда, дальше действует гейт выше. Чистая функция.
bool should_start_next_iteration(int depth, long long elapsed_ms, long long soft_ms,
                                 bool unstable_last, long long last_iter_duration_ms = 0,
                                 long long hard_ms = -1) noexcept;

// Редукция LMR для тихого хода: 1 + int(ln(depth) * ln(legal) / 2) по
// целочисленной Q16-таблице логарифмов (search.cpp), с зажимом индексов
// таблицы в [0, 256] и итоговой редукции в [0, depth-2]. Чистая функция.
int lmr_reduction(int depth, int legal);

// Check extension: углубление узла в шахе. Разрешено при depth < 64 и
// ply < 2*root_depth (глубина текущей итерации). Чистая функция.
bool check_extension_allowed(int depth, int ply, int root_depth) noexcept;

// Internal iterative reductions (IIR): на не-PV узлах вне шаха без TT-хода
// при достаточной глубине уменьшаем глубину на 1, чтобы поиск записал
// TT-ход для сортировки на следующей итерации. Порог kIirMinDepth = 4
// консервативный: при меньшей глубине редукция на 1 слишком заметно режет
// горизонт, а дерево и так невелико. В корне и PV-узлах IIR не нужен
// (нужна полная PV-глубина), в шахе ответы обязательны, вблизи 50-ходовой
// ничьей (rule50 >= 90, как у RFP/razoring/LMP) редукция выключена.
// При наличии TT-хода сортировка уже есть — редукция не применяется.
constexpr int kIirMinDepth = 4;
constexpr int kIirReduction = 1;
constexpr int kIirRule50Limit = 90;

// Условия применимости IIR: не-PV, не корень (ply > 0), не шах, глубина
// >= kIirMinDepth, rule50 < kIirRule50Limit и у узла нет TT-хода.
// Чистая функция.
bool iir_applicable(int depth, int ply, bool pv_node, bool in_check, int rule50,
                    bool has_tt_move) noexcept;

// Глубина узла после IIR: depth - kIirReduction при применимости, иначе
// исходная глубина. Чистая функция (ровно одна редукция на входе в узел).
int iir_depth(int depth, int ply, bool pv_node, bool in_check, int rule50,
              bool has_tt_move) noexcept;

// Reverse futility pruning (RFP): базовые консервативные коэффициенты.
// Порог растёт линейно с глубиной (margin * depth), глубже kRfpMaxDepth
// отсечение не применяется; вблизи 50-ходовой ничьей (rule50 >= 90, как у
// NMP) RFP выключен. Значения подобраны без тюнинга, с запасом: 640 cp на
// глубине 8 отсекают только позиции с явным перевесом над beta.
constexpr int kRfpMargin = 80;
constexpr int kRfpMaxDepth = 8;
constexpr int kRfpRule50Limit = 90;

// Условия применимости RFP к узлу: не-PV, не корень (ply > 0), не шах,
// глубина 1..kRfpMaxDepth, rule50 < kRfpRule50Limit, beta не в матовой
// области (|beta| < MATE - MAX_PLY). Чистая функция.
bool rfp_applicable(int depth, int ply, bool pv_node, bool in_check, int rule50, int beta) noexcept;

// RFP-порог: static_eval >= beta + kRfpMargin * depth. Чистая функция.
bool rfp_margin_ok(int static_eval, int beta, int depth) noexcept;

// RFP-отсечение с гардом терминальности: без легального хода (пат/мат) на
// узле отсечения нет, чтобы статическая оценка не подменила 0/мат. Возврат
// static_eval при срабатывании — fail-soft (>= beta). Чистая функция.
bool rfp_cutoff(int static_eval, int beta, int depth, bool has_legal_move) noexcept;

// Razoring: на малых не-PV узлах вне шаха при статической оценке сильно
// ниже alpha узел сначала проверяется упрощённым qsearch; если qsearch не
// превышает alpha, его верхняя граница возвращается вместо полного перебора.
// Коэффициенты консервативные, без тюнинга: margin = 100 + 300 * depth cp
// (400/700/1000 cp на глубинах 1/2/3). На глубине 1 порог строже futility
// (300 cp), поэтому razoring не подменяет futility на близких оценках; при
// qsearch > alpha узел продолжает обычный поиск (RFP здесь не пересекается:
// он требует eval >= beta + margin, а razoring — eval < alpha - margin).
constexpr int kRazorMarginBase = 100;
constexpr int kRazorMarginPerDepth = 300;
constexpr int kRazorMaxDepth = 3;
constexpr int kRazorRule50Limit = 90;

// Условия применимости razoring: не-PV, не корень (ply > 0), не шах,
// глубина 1..kRazorMaxDepth, rule50 < kRazorRule50Limit, alpha не в матовой
// области (|alpha| < MATE - MAX_PLY). Чистая функция.
bool razor_applicable(int depth, int ply, bool pv_node, bool in_check, int rule50,
                      int alpha) noexcept;

// Razoring-порог: static_eval < alpha - (kRazorMarginBase + kRazorMarginPerDepth*depth).
// Чистая функция; арифметика в 64 битах, без переполнения на краях int.
bool razor_margin_ok(int static_eval, int alpha, int depth) noexcept;

// Late move pruning (LMP): на малых не-PV узлах вне шаха после `limit`
// легальных ходов тихие ходы, не дающие шах, пропускаются. Взятия (включая
// e.p.), все превращения, шахи, PV-узлы, корень, узлы в шахе и позиции
// вблизи 50-ходовой ничьей (rule50 >= kLmpRule50Limit) не трогаются.
// На futility-узлах (depth==1, не-PV, вне шаха) LMP не применяется: futility
// уже отсекает допустимые тихие ходы, а защищённые его draw-гардами ходы в
// повторение/пат/rule50>=100 отсекать нельзя, иначе нарушается верхняя
// граница futility_base + 300. rule50 проверяется у текущего узла до хода
// (как у RFP/razoring/NMP), а не у позиции после хода.
// Коэффициенты консервативные, без тюнинга: не более kLmpMaxDepth глубины,
// порог kLmpBase + depth*depth (4/7/12/19 легальных ходов на глубинах 1..4);
// ходы сверх порога не ищутся (строгое legal > limit).
constexpr int kLmpBase = 3;
constexpr int kLmpMaxDepth = 4;
constexpr int kLmpRule50Limit = 90;

// Условия применимости LMP к узлу: не-PV, не корень (ply > 0), не шах,
// глубина 1..kLmpMaxDepth, rule50 < kLmpRule50Limit. Чистая функция.
bool lmp_applicable(int depth, int ply, bool pv_node, bool in_check, int rule50) noexcept;

// Порог числа легальных ходов для глубины: kLmpBase + depth*depth при
// глубине 1..kLmpMaxDepth, иначе 0 (неприменимо). Чистая функция.
int lmp_move_limit(int depth) noexcept;

// Признак пропуска хода по LMP: узел применим, ход тихий (не взятие, не
// e.p., не превращение), не даёт шах и число уже обработанных легальных
// ходов строго больше порога. rule50 — текущего узла до хода. Чистая функция.
bool lmp_prune(int legal, int depth, int ply, bool pv_node, bool in_check, int rule50, bool quiet,
               bool gives_check) noexcept;

// Предел ply поиска (стек MovePickerWorkspace/killers/PV). Совпадает с
// прежним MAX_PLY в search.cpp; ply >= kMaxSearchPly - 1 обрабатывается как
// горизонт.
constexpr int kMaxSearchPly = 128;

// Масштаб и потолок history-gravity: entry += bonus - entry * |bonus| / 16384.
// Фиксированная точка при постоянном бонусе — ±16384; бонус depth*depth при
// kMaxSearchDepth=128 тоже <= 16384. Значения таблиц насыщаются в
// [-kHistoryMax, kHistoryMax], поэтому переполнение int невозможно.
constexpr int kHistoryMax = 16384;

// Размер ключа continuation history: (тип фигуры, клетка назначения).
// Тип фигуры — PieceType (0..5), клетка — 0..63, всего 384 значения.
constexpr int kContKeyCount = PIECE_TYPE_NB * SQUARE_NB;

// Gravity-обновление записи history. Входные entry/bonus зажимаются в
// [-kHistoryMax, kHistoryMax], арифметика в 64 битах (без UB на INT_MIN/INT_MAX),
// результат тоже насыщается в [-kHistoryMax, kHistoryMax]. Чистая функция.
int history_gravity_update(int entry, int bonus) noexcept;

// Затухание history между поисками: деление на 2 с усечением к нулю
// (детерминированно, без переполнения даже на INT_MIN). Чистая функция.
int history_decay(int value) noexcept;

// Переносимое между вызовами search() состояние эвристик порядка ходов:
// killers, history, countermove и continuation history. Владелец (UCI) держит
// его между ходами и сбрасывает на ucinewgame; search() без явного состояния
// создаёт свежее локальное (удобно для изолированных тестов).
class SearchState {
  public:
    SearchState();

    // Полный сброс: killers/history/countermove/continuation обнуляются.
    // Вызывается на ucinewgame; новый SearchState эквивалентен clear().
    void clear() noexcept;

    // Затухание в начале нового поиска (ровно один раз на search()):
    // history и continuation делятся на 2, у killers остаётся только первый
    // слот (второй очищается). Countermove не затухает — записи перезаписываются
    // при beta cutoff. Не вызывается между итерациями внутри одного поиска.
    void decay() noexcept;

    Move killer(int ply, int slot) const noexcept;
    // Записать killer: m становится первым, прежний первый сдвигается во
    // второй; дубль первого не сдвигает слоты.
    void record_killer(int ply, Move m) noexcept;

    int history(Color c, Square from, Square to) const noexcept;
    // Gravity-обновление history[color][from][to] на bonus.
    void update_history(Color c, Square from, Square to, int bonus) noexcept;
    const int (*history_slice(Color c) const noexcept)[SQUARE_NB];

    // Countermove по предыдущему ходу соперника: ключ (цвет предыдущего
    // хода, from, to). Хранит ответный ход стороны, которой теперь ходить.
    Move countermove(Color prev_mover, Square from, Square to) const noexcept;
    void set_countermove(Color prev_mover, Square from, Square to, Move reply) noexcept;

    // Continuation history: slot 0 — предыдущий ход, slot 1 — ход через один.
    // Ключи prev_key/cur_key — (тип фигуры * 64 + to), вне [0, kContKeyCount)
    // чтение возвращает 0, запись игнорируется (без выхода за границы).
    int continuation(int slot, int prev_key, int cur_key) const noexcept;
    void update_continuation(int slot, int prev_key, int cur_key, int bonus) noexcept;
    // Срез таблицы для фиксированного prev_key (kContKeyCount int): nullptr
    // при недопустимом slot/prev_key. Используется MovePicker для сортировки.
    const int* continuation_slice(int slot, int prev_key) const noexcept;

    bool has_any_history() const noexcept;
    bool has_any_countermove() const noexcept;
    bool has_any_continuation() const noexcept;

  private:
    int history_[COLOR_NB][SQUARE_NB][SQUARE_NB]{};
    Move countermove_[COLOR_NB][SQUARE_NB][SQUARE_NB]{};
    std::array<std::array<Move, 2>, kMaxSearchPly> killers_{};
    // 2 слота * kContKeyCount * kContKeyCount записей (плоско, ~1.2 МБ).
    std::vector<int> continuation_;
};

// Поиск работает с копией позиции. stop читается из другого потока.
// state == nullptr — свежее локальное SearchState на один вызов (история не
// переносится); state != nullptr — эвристики затухают в начале поиска и
// обновляются на месте, оставаясь доступными для следующих вызовов.
// ponderhit != nullptr — старт в режиме pondering (до ponderhit внешние
// soft/hard/movetime не ограничивают поиск; после ponderhit бюджет времени
// отсчитывается от момента hit). Если *ponderhit уже true на старте, поиск
// идёт в обычном режиме с начала. nullptr — обычный поиск.
SearchResult search(Position pos, const SearchLimits& limits, const std::atomic<bool>& stop,
                    TranspositionTable& tt, const SearchInfoCallback& on_info = {},
                    const SearchElapsedCallback& elapsed_ms_fn = {}, SearchState* state = nullptr,
                    const std::atomic<bool>* ponderhit = nullptr,
                    const SearchTablebaseConfig* tablebase = nullptr);

} // namespace pike
