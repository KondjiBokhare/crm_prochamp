import { safeInternalPath, safeBannerImage, safeHexColor } from "../../utils/safeDisplayUrl";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { getStorefrontBanners, recordBannerClick, recordBannerImpression } from "../../services/crmService";

function shadeHex(hex, factor = 0.62) {
  const match = /^#([0-9a-f]{6})$/i.exec(String(hex || ""));
  if (!match) return "#061a3c";
  const value = match[1];
  const channels = [0, 2, 4].map((start) => Math.round(parseInt(value.slice(start, start + 2), 16) * factor));
  return `#${channels.map((channel) => channel.toString(16).padStart(2, "0")).join("")}`;
}

function PromoBannerSection() {
  const [banners, setBanners] = useState([]);
  const [loading, setLoading] = useState(true);
  const tracked = useRef(new Set());

  useEffect(() => {
    let active = true;
    getStorefrontBanners({ placement: "PROMO" })
      .then((items) => { if (active) setBanners(items); })
      .catch(() => { if (active) setBanners([]); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    for (const banner of banners) {
      if (banner.id == null || tracked.current.has(banner.id)) continue;
      tracked.current.add(banner.id);
      recordBannerImpression(banner.id).catch(() => {});
    }
  }, [banners]);

  if (loading || banners.length === 0) return null;

  return (
    <section className="promo-section promo-section-managed" aria-label="Current promotions">
      {banners.map((banner) => {
        const baseColor = safeHexColor(banner.backgroundColor, "#1266bb");
        const imageUrl = safeBannerImage(banner.imageUrl);
        const textColor = safeHexColor(banner.textColor, "#ffffff");
        const style = imageUrl
          ? { background: `linear-gradient(90deg, rgba(0,0,0,.62), rgba(0,0,0,.12)), url("${imageUrl}") center / cover no-repeat`, color: textColor }
          : { background: `linear-gradient(135deg, ${shadeHex(baseColor, 0.62)} 0%, ${baseColor} 100%)`, color: textColor };
        const handleClick = () => { recordBannerClick(banner.id).catch(() => {}); };
        const targetUrl = safeInternalPath(banner.targetUrl) || "/products";
        const action = <Link className="promo-button" to={targetUrl} onClick={handleClick}>{banner.buttonText || "Shop Now"} →</Link>;

        return (
          <article key={banner.id} className="promo-banner promo-banner-managed" style={style}>
            <div className="promo-content">
              {banner.eyebrow && <span className="promo-brand">{banner.eyebrow}</span>}
              <h2>{banner.title}</h2>
              {banner.subtitle && <p>{banner.subtitle}</p>}
              {action}
            </div>
            {!imageUrl && <div className="promo-product" aria-hidden="true" />}
          </article>
        );
      })}
    </section>
  );
}

export default PromoBannerSection;
