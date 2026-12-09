import "./style.css";

const button = document.querySelector("#check-button");
const result = document.querySelector("#result");

button.addEventListener("click", () => {
  result.textContent = "JavaScript is working too.";
});
