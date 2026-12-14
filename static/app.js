const questionInput = document.querySelector("#question-input")
const sendButton = document.querySelector("#send-button")
const statusText = document.querySelector("#status")
const answerBox = document.querySelector("#answer")

async function sendQuestion() {
    const question = questionInput.value.trim();

    console.log("입력한 질문 : ", question);

    if (question === "") {
        statusText.textContent = "질문을 입력하세요.";
        return;
    }

    statusText.textContent = "서버에 질문을 보내는 중입니다.";
    answerBox.textContent = "";

    const requestData = {question: question};
    console.log("전송할 JSON 데이터 :", requestData);
    try {
        const response = await fetch("/ask", {
            method: "POST",
            headers: {"Content-Type" : "application/json"},
            body: JSON.stringify(requestData)
        });
        console.log("HTTP 상태 코드 : ", response.status);

        const responseData = await response.json();
        console.log("서버 응답 데이터 : ", responseData);
        if (!response.ok) {
            throw  new Error("서버 요청에 실패했습니다.")
        }
        statusText.textContent = "응답을 받았습니다."
        answerBox.textContent = responseData.answer;
    } catch (error) {
        console.error("요청 오류 : ", error);
        statusText.textContent = "오류가 발생했습니다.";
        answerBox.textContent = error.message;
    }

}

sendButton.addEventListener("click", sendQuestion);

questionInput.addEventListener("keydown", function (event) {
   if (event.key === "Enter") {
       sendQuestion();
   }
});