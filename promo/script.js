const nav = document.querySelector(".site-nav");

const updateNav = () => {
  nav.classList.toggle("is-scrolled", window.scrollY > 8);
};

window.addEventListener("scroll", updateNav, { passive: true });
updateNav();

document.querySelectorAll('a[href^="#"]').forEach((link) => {
  link.addEventListener("click", (event) => {
    const target = document.querySelector(link.getAttribute("href"));
    if (!target) return;
    event.preventDefault();
    target.scrollIntoView({ behavior: "smooth", block: "start" });
  });
});
