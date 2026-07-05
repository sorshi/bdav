<?php
/*
 * foltia API v1 共通ブートストラップ
 *
 * - foltia 既存の m_connect()/readconfig()/login() を流用
 * - $useenvironmentpolicy == 1 の環境では Basic Auth を要求
 * - JSON 出力ヘルパ
 *
 * PHP 5.3.3 互換 (CentOS 6 想定)
 */

// このファイルは foltia ツリーの php/api/v1/ に配置する想定。
// phpcommon は ../../phpcommon
include_once dirname(__FILE__) . "/../../phpcommon/foltialib.php";

function api_open_db_and_auth() {
    $con = m_connect();
    readconfig($con);

    // foltia の Basic Auth と同じ仕組みを踏襲
    global $useenvironmentpolicy;
    if (isset($useenvironmentpolicy) && $useenvironmentpolicy == 1) {
        if (!isset($_SERVER['PHP_AUTH_USER'])) {
            header("WWW-Authenticate: Basic realm=\"foltia\"");
            header("HTTP/1.0 401 Unauthorized");
            api_send_error(401, "authentication required");
            exit;
        }
        // foltia の login() は失敗時に redirect する設計のため、
        // API ではログイン状況だけ確認し、失敗なら 401 を返す
        // (redirectlogin() に飛ぶと API 利用者が困るため簡易チェック)
        $name = $_SERVER['PHP_AUTH_USER'];
        $passwd = $_SERVER['PHP_AUTH_PW'];
        if (!api_check_login($con, $name, $passwd)) {
            header("HTTP/1.0 401 Unauthorized");
            api_send_error(401, "invalid credentials");
            exit;
        }
    }
    return $con;
}

function api_check_login($con, $name, $passwd) {
    // foltia の login() ロジックを最小限に流用 (DB クエリで照合)
    if (mb_ereg('[^0-9a-zA-Z]', $name) || mb_ereg('[^0-9a-zA-Z]', $passwd)) {
        return false;
    }
    $query = "SELECT passwd1 FROM foltia_envpolicy WHERE name = :name";
    try {
        $stmt = $con->prepare($query);
        $stmt->execute(array(':name' => $name));
        $row = $stmt->fetch(PDO::FETCH_ASSOC);
    } catch (PDOException $e) {
        return false;
    }
    if (!$row) {
        return false;
    }
    // foltia のパスワード照合: 平文 == md5(平文) かどっちか。foltia の login() に合わせる
    return ($passwd === $row['passwd1']) || (md5($passwd) === $row['passwd1']);
}

function api_send_json($data, $status = 200) {
    if ($status !== 200) {
        header("HTTP/1.0 " . $status);
    }
    header("Content-Type: application/json; charset=utf-8");
    header("Cache-Control: no-cache, must-revalidate");
    if (defined('JSON_UNESCAPED_UNICODE') && defined('JSON_UNESCAPED_SLASHES')) {
        echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    } else {
        // PHP 5.3 fallback: \uXXXX escaped (still valid UTF-8 once decoded by client)
        echo json_encode($data);
    }
}

function api_send_error($status, $message, $extra = array()) {
    $body = array("error" => $message, "status" => $status);
    foreach ($extra as $k => $v) {
        $body[$k] = $v;
    }
    api_send_json($body, $status);
}

// クライアントから受け取ったファイル名を basename 化してサニタイズ
function api_normalize_basename($raw) {
    if ($raw === null) return null;
    $s = (string)$raw;
    // ディレクトリ区切りで分割して最後の要素のみ
    $parts = preg_split('#[/\\\\]#', $s);
    $base = end($parts);
    // 制御文字や 0x00 を除去
    $base = preg_replace('/[\x00-\x1F]/', '', $base);
    return $base;
}

// foltia の startdatetime (bigint YYYYMMDDHHMMSS) を ISO 8601 (+09:00) に
function api_bigint_to_iso8601($num) {
    if ($num === null || $num === '' || $num === 0) return null;
    $s = (string)$num;
    // 14桁未満ならパディングの可能性も — 厳密には 14桁前提
    if (strlen($s) !== 14) return $s;
    return substr($s, 0, 4) . "-" . substr($s, 4, 2) . "-" . substr($s, 6, 2)
         . "T" . substr($s, 8, 2) . ":" . substr($s, 10, 2) . ":" . substr($s, 12, 2)
         . "+09:00";
}

function api_band_name($band) {
    $b = (int)$band;
    if ($b === 0) return "terrestrial";
    if ($b === 1) return "BS";
    if ($b === 2) return "CS";
    return "unknown";
}

// band から ARIB original_network_id を推定 (BS=4, CS=7 が一般的)
function api_band_to_onid($band) {
    $b = (int)$band;
    if ($b === 1) return 4;
    if ($b === 2) return 7;
    return null; // terrestrial は MUX 単位で異なるため不明
}

// cminfo 行配列から「全境界点のソート済み重複排除」リストを作る
function api_derive_chapters_sec($cminfo) {
    $points = array();
    foreach ($cminfo as $c) {
        $points[] = (float)$c['start_sec'];
        $points[] = (float)$c['stop_sec'];
    }
    if (empty($points)) return array();
    $unique = array_unique($points, SORT_NUMERIC);
    sort($unique, SORT_NUMERIC);
    // 0.0 ぴったりの先頭は削っても良いが、BDAV 側で 0 はフィルタするのでそのまま残す
    return array_values($unique);
}
