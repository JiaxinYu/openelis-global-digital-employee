import React, { useState } from "react";
import PropTypes from "prop-types";
import {
  DEFAULT_DE_AVATAR_URL,
  getDigitalEmployeeAvatarUrl,
} from "../avatarConfig";

/**
 * 數位員工頭像（圓形）。用在 Widget 標題列與右下角啟動按鈕。
 * 純裝飾：旁邊已有「數位員工」文字或 aria-label，所以 alt="" 並 aria-hidden。
 * 設定的頭像網址載入失敗時，退回內建預設頭像（避免出現空白圓圈）。
 */
const DigitalEmployeeAvatar = ({ className = "", testId }) => {
  const [failed, setFailed] = useState(false);
  const src = failed ? DEFAULT_DE_AVATAR_URL : getDigitalEmployeeAvatarUrl();
  return (
    <img
      className={`de-avatar ${className}`.trim()}
      src={src}
      alt=""
      aria-hidden="true"
      draggable={false}
      data-testid={testId}
      onError={() => {
        if (!failed && src !== DEFAULT_DE_AVATAR_URL) setFailed(true);
      }}
    />
  );
};

DigitalEmployeeAvatar.propTypes = {
  className: PropTypes.string,
  testId: PropTypes.string,
};

export default DigitalEmployeeAvatar;
